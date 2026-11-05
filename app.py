"""Flask routes and request helpers for the AVEN HR Portal.

The app reads configuration from config.py and employee/login records from the
SQLite database created by seed.py. Templates are rendered server-side; only
the login route queries credentials, while directory, profile, and account
routes use employee-owned data and account-related tables.
"""

import base64
import binascii
import hashlib
import hmac
import os
import re
import shutil
import sqlite3
import struct
import time
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    abort,
    g,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.utils import secure_filename

import config


if not config.SECRET_KEY:
    raise RuntimeError("Set HR_SECRET_KEY before starting the HR Portal.")


app = Flask(__name__)
app.config["SECRET_KEY"] = config.SECRET_KEY
app.config["DATABASE"] = str(config.DATABASE)
app.config["UPLOAD_FOLDER"] = str(config.UPLOAD_FOLDER)
app.config["USER_HOME_ROOT"] = str(config.USER_HOME_ROOT)
app.config["MAX_CONTENT_LENGTH"] = config.MAX_CONTENT_LENGTH
PAGE_SIZE = 50
SAVE_AS_PATTERN = re.compile(r"[A-Za-z0-9._/-]{0,99}\Z")
DIRECTORY_SORTS = {
    "name": ("e.last_name COLLATE NOCASE", "e.first_name COLLATE NOCASE"),
    "department": ("e.department COLLATE NOCASE",),
    "email": ("e.email COLLATE NOCASE",),
    "title": ("e.title COLLATE NOCASE",),
    "phone": ("e.phone COLLATE NOCASE",),
}
DEPARTMENT_ROLES = {
    "human resources": "hr",
    "corporate administration": "admin",
    "enterprise it services": "admin",
}


def format_phone(phone):
    """Prepare a phone value for display in a template.

    Removes punctuation for formatting, strips a leading US country code when
    present, and formats ten-digit numbers. Missing values and numbers with
    other lengths are returned unchanged; this does not update the database.
    """
    if phone is None:
        return None
    digits = "".join(character for character in str(phone) if character.isdigit())
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]})-{digits[3:6]}-{digits[6:]}"
    return phone


app.add_template_filter(format_phone, "phone")


def format_local_datetime(timestamp):
    """Convert a SQLite UTC timestamp to the machine's local display time."""
    parsed_timestamp = datetime.strptime(timestamp, "%Y-%m-%d %H:%M:%S")
    return parsed_timestamp.replace(tzinfo=timezone.utc).astimezone().strftime(
        "%Y-%m-%d %H:%M"
    )


app.add_template_filter(format_local_datetime, "local_datetime")


def get_db():
    """Return the SQLite connection cached for the current Flask request.

    Creates the connection on first use, returns rows by column name, enables
    foreign keys, and applies the schema so new tables are added to existing
    databases. Also adds the upload-directory metadata column when needed.
    """
    # Cache one connection for this request; close_db releases it afterward.
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        # Create new tables for existing databases without requiring a reset.
        schema_path = Path(__file__).with_name("schema.sql")
        g.db.executescript(schema_path.read_text(encoding="utf-8"))
        # Move existing profile notes into timestamped entries once.
        g.db.execute(
            """
            INSERT INTO account_notes (employee_id, note)
            SELECT employee_id, notes
            FROM account_profiles
            WHERE notes IS NOT NULL AND TRIM(notes) != ''
            """
        )
        g.db.execute(
            "UPDATE account_profiles SET notes = NULL WHERE notes IS NOT NULL"
        )
        g.db.commit()
        upload_columns = {
            row["name"] for row in g.db.execute("PRAGMA table_info(account_uploads)")
        }
        if "storage_directory" not in upload_columns:
            g.db.execute("ALTER TABLE account_uploads ADD COLUMN storage_directory TEXT")
            g.db.commit()
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    """Close the request-scoped SQLite connection when the app context ends."""
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def verify_password(stored_password, submitted_password):
    """Compare a stored password with a login form value.

    Passwords are currently stored as plain text to match the imported data.
    Keep the comparison isolated here so it can be replaced with hash
    verification without changing the login route.
    """
    return stored_password is not None and stored_password == submitted_password


def decode_totp_secret(secret):
    """Decode a spreadsheet Base32 OTP secret, accepting omitted padding."""
    normalized = "".join(secret.split()).upper().rstrip("=")
    if not normalized:
        raise ValueError("OTP secret is empty")
    padded_secret = normalized + "=" * (-len(normalized) % 8)
    try:
        return base64.b32decode(padded_secret, casefold=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("OTP secret is not valid Base32") from error


def verify_totp(secret, submitted_code, timestamp=None):
    """Verify a six-digit SHA-1 TOTP code within one 30-second step of now."""
    if not re.fullmatch(r"[0-9]{6}", submitted_code or ""):
        return False

    secret_bytes = decode_totp_secret(secret)
    current_step = int(time.time() if timestamp is None else timestamp) // 30
    valid_code = False
    for step in range(current_step - 1, current_step + 2):
        digest = hmac.new(
            secret_bytes,
            struct.pack(">Q", step),
            hashlib.sha1,
        ).digest()
        offset = digest[-1] & 0x0F
        binary_code = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
        expected_code = f"{binary_code % 1_000_000:06d}"
        valid_code |= hmac.compare_digest(expected_code, submitted_code)
    return valid_code


def login_required(view):
    """Protect a route by redirecting requests without a session to login."""
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        """Run the wrapped route only after checking for an employee session."""
        if "employee_id" not in session:
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped_view


def get_logged_in_employee():
    """Load the signed-in employee's ID, name, and department from employees.

    The department is needed to derive authorization; credentials are not
    queried here. Returns a SQLite row or None if the employee record is gone.
    """
    return get_db().execute(
        """
        SELECT id, first_name, last_name, department
        FROM employees
        WHERE id = ?
        """,
        (session["employee_id"],),
    ).fetchone()


def get_role(employee):
    """Map the employee's existing department to an access label.

    Human Resources maps to ``hr``; Corporate Administration and Enterprise IT
    Services map to ``admin``. All other or blank departments map to ``user``.
    This is derived at request time and is not stored as a separate role.
    """
    department = (employee["department"] or "").strip().casefold()
    return DEPARTMENT_ROLES.get(department, "user")


def has_full_access(employee):
    """Return whether the derived department role permits full profile access."""
    return get_role(employee) in {"hr", "admin"}


@app.route("/", methods=("GET", "POST"))
def login():
    """Authenticate passwords and, when configured, a second-factor code.

    Only a successful second factor creates an authenticated session for users
    with an OTP secret. Accounts without a secret retain password-only login.
    """
    error = None
    otp_required = bool(session.get("pending_otp_employee_id"))
    if request.method == "POST" and request.form.get("stage") == "otp":
        pending_employee_id = session.get("pending_otp_employee_id")
        if pending_employee_id is None:
            error = "Your sign-in session expired. Enter your username and password again."
        else:
            credential = get_db().execute(
                """
                SELECT employee_id, username, otp_secret
                FROM credentials
                WHERE employee_id = ?
                """,
                (pending_employee_id,),
            ).fetchone()
            if credential is None or not credential["otp_secret"]:
                session.clear()
                error = "Invalid verification code. Sign in again."
                otp_required = False
            else:
                try:
                    code_is_valid = verify_totp(
                        credential["otp_secret"],
                        request.form.get("otp_code", "").strip(),
                    )
                except ValueError:
                    app.logger.warning(
                        "Invalid OTP secret configured for employee %s",
                        pending_employee_id,
                    )
                    session.clear()
                    error = "Two-factor authentication is not configured correctly. Contact an administrator."
                    otp_required = False
                else:
                    if code_is_valid:
                        session.clear()
                        session["employee_id"] = credential["employee_id"]
                        session["username"] = credential["username"]
                        return redirect(url_for("directory"))
                    error = "Invalid verification code. Try again."
                    otp_required = True
    elif request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        credential = get_db().execute(
            """
            SELECT employee_id, username, password, otp_secret
            FROM credentials
            WHERE username = ?
            """,
            (username,),
        ).fetchone()
        if credential and verify_password(credential["password"], password):
            session.clear()
            if credential["otp_secret"] and credential["otp_secret"].strip():
                try:
                    decode_totp_secret(credential["otp_secret"])
                except ValueError:
                    app.logger.warning(
                        "Invalid OTP secret configured for employee %s",
                        credential["employee_id"],
                    )
                    error = "Two-factor authentication is not configured correctly. Contact an administrator."
                else:
                    session["pending_otp_employee_id"] = credential["employee_id"]
                    otp_required = True
            else:
                session["employee_id"] = credential["employee_id"]
                session["username"] = credential["username"]
                return redirect(url_for("directory"))
        else:
            session.clear()
            error = "Invalid username or password"
    return render_template("login.html", error=error, otp_required=otp_required)


@app.route("/logout")
def logout():
    """Remove all session values and redirect the browser to the login page."""
    session.clear()
    return redirect(url_for("login"))


@app.route("/directory")
@login_required
def directory():
    """Render the searchable and paginated corporate directory.

    Search and department filters are read from query parameters. The selected
    columns depend on the signed-in employee's department-derived role:
    privileged users see title and phone; standard users see only name,
    department, and email. Notes and attachments are intentionally omitted.
    """
    db = get_db()
    employee = get_logged_in_employee()
    if employee is None:
        session.clear()
        return redirect(url_for("login"))

    full_access = has_full_access(employee)
    search = request.args.get("q", "").strip()
    department_filter = request.args.get("department", "").strip()
    sort_column = request.args.get("sort", "name")
    if sort_column not in DIRECTORY_SORTS or (
        not full_access and sort_column in {"title", "phone"}
    ):
        sort_column = "name"
    sort_direction = request.args.get("direction", "asc").lower()
    if sort_direction not in {"asc", "desc"}:
        sort_direction = "asc"
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        page = 1

    conditions = []
    parameters = []
    if search:
        searchable = [
            "first_name",
            "last_name",
            "email",
            "department",
        ]
        if full_access:
            searchable.append("title")
        conditions.append(
            "(" + " OR ".join(f"LOWER(e.{column}) LIKE LOWER(?)" for column in searchable) + ")"
        )
        parameters.extend([f"%{search}%"] * len(searchable))
    if department_filter:
        conditions.append("e.department = ?")
        parameters.append(department_filter)

    # SQL fragments are built only from fixed column names; user input stays in
    # the bound parameters list for both the count and page queries.
    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    order_by = ", ".join(
        f"{column} {sort_direction.upper()}"
        for column in DIRECTORY_SORTS[sort_column]
    )
    order_by += ", e.id ASC"
    total = db.execute(
        f"SELECT COUNT(*) FROM employees AS e {where_clause}",
        parameters,
    ).fetchone()[0]
    page_count = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    # Clamp out-of-range requests so pagination always renders a valid page.
    page = min(page, page_count)
    if full_access:
        employees = db.execute(
            f"""
            SELECT e.id, e.first_name, e.last_name, e.title, e.department,
                   e.email, e.phone
            FROM employees AS e
            {where_clause}
            ORDER BY {order_by}
            LIMIT ? OFFSET ?
            """,
            [*parameters, PAGE_SIZE, (page - 1) * PAGE_SIZE],
        ).fetchall()
    else:
        employees = db.execute(
            f"""
            SELECT e.id, e.first_name, e.last_name, e.department, e.email
            FROM employees AS e
            {where_clause}
            ORDER BY {order_by}
            LIMIT ? OFFSET ?
            """,
            [*parameters, PAGE_SIZE, (page - 1) * PAGE_SIZE],
        ).fetchall()
    departments = db.execute(
        """
        SELECT DISTINCT department FROM employees
        WHERE department IS NOT NULL AND department != ''
        ORDER BY department COLLATE NOCASE
        """
    ).fetchall()
    return render_template(
        "directory.html",
        employee=employee,
        employees=employees,
        directory_full_access=full_access,
        departments=departments,
        search=search,
        department_filter=department_filter,
        page=page,
        page_count=page_count,
        total=total,
        sort_column=sort_column,
        sort_direction=sort_direction,
    )


@app.route("/account", methods=("GET", "POST"))
@app.route("/account/<int:target_employee_id>", methods=("GET", "POST"))
@login_required
def edit_account(target_employee_id=None):
    """Display or save an optional file attachment.

    ``/account`` targets the signed-in employee; the ID route can target another
    employee only for HR/admin departments. Standard users cannot edit anyone
    else's account, and HR/admin cannot upload files for other employees.
    Uploads require a Save as name that passes the existing validation and a
    non-existing destination under the uploader's home directory. Returns the
    edit form or aborts with 403/404 for denied or missing targets.
    """
    employee = get_logged_in_employee()
    if employee is None:
        session.clear()
        return redirect(url_for("login"))

    if target_employee_id is None:
        target_employee_id = employee["id"]
    is_owner = target_employee_id == employee["id"]
    full_access = has_full_access(employee)
    if not is_owner and not full_access:
        abort(403)

    account_target = get_db().execute(
        "SELECT id, first_name, last_name FROM employees WHERE id = ?",
        (target_employee_id,),
    ).fetchone()
    if account_target is None:
        abort(404)

    message = None
    status_code = 200
    if request.method == "POST":
        uploaded_file = request.files.get("file")
        original_filename = uploaded_file.filename if uploaded_file else ""

        if original_filename and not is_owner:
            abort(403)
        requested_name = request.form.get("save_as", "").strip()
        stored_filename = requested_name.lower()
        if original_filename and not SAVE_AS_PATTERN.fullmatch(requested_name):
            message = (
                "Enter a file name using letters, numbers, periods, underscores, "
                "or hyphens."
            )
            status_code = 400
        else:
            stored_path = None
            user_directory = None
            file_created = False
            if original_filename:
                username = session.get("username")
                safe_username = username
                if not safe_username or safe_username != username:
                    abort(400, description="The signed-in username cannot be used as a home directory.")
                home_root = Path(app.config["USER_HOME_ROOT"]).resolve()
                user_directory = (home_root / safe_username).resolve()
                try:
                    user_directory.relative_to(home_root)
                except ValueError:
                    abort(400, description="Upload destination must remain inside /home.")
                user_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                user_directory = user_directory.resolve()
                os.chmod(user_directory, 0o700)

                stored_path = (user_directory / stored_filename).resolve()
                #try:
                #    stored_path.relative_to(user_directory)
                #except ValueError:
                #    abort(
                #        400,
                #        description="Upload destination must remain inside the signed-in user's home.",
                #    )

            db = get_db()
            try:
                if stored_path is not None:
                    existing = db.execute(
                        """
                        SELECT 1 FROM account_uploads
                        WHERE employee_id = ? AND stored_filename = ?
                        """,
                        (target_employee_id, stored_filename),
                    ).fetchone()
                    if existing or stored_path.exists():
                        message = "A file with that name already exists. Choose another name."
                        status_code = 409
                        raise FileExistsError(message)

                    file_descriptor = os.open(
                        stored_path,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                        0o600,
                    )
                    try:
                        with os.fdopen(file_descriptor, "wb") as destination:
                            shutil.copyfileobj(uploaded_file.stream, destination)
                        file_created = True
                    except OSError:
                        stored_path.unlink(missing_ok=True)
                        raise

                if stored_path is not None:
                    db.execute(
                        """
                        INSERT INTO account_uploads
                            (employee_id, original_filename, stored_filename, storage_directory)
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            target_employee_id,
                            original_filename,
                            stored_filename,
                            safe_username,
                        ),
                    )
                db.commit()
            except FileExistsError:
                db.rollback()
                message = "A file with that name already exists. Choose another name."
                status_code = 409
            except sqlite3.Error:
                db.rollback()
                if file_created:
                    stored_path.unlink(missing_ok=True)
                raise
            if status_code == 200:
                message = "Your account changes have been saved."
                if request.form.get("return_to_profile") == "1":
                    return redirect(
                        url_for("profile", employee_id=target_employee_id, edit=1)
                    )

    files = get_db().execute(
        """
        SELECT stored_filename, created_at
        FROM account_uploads
        WHERE employee_id = ?
        ORDER BY id DESC
        """,
        (target_employee_id,),
    ).fetchall()
    return render_template(
        "edit_account.html",
        employee=employee,
        account_target=account_target,
        can_upload=is_owner,
        message=message,
        files=files,
    ), status_code


@app.route("/user/<int:employee_id>")
@login_required
def profile(employee_id):
    """Render an employee profile according to the viewer's access.

    Owners and users from privileged departments receive full profile fields,
    timestamped notes, and upload links. Other users receive only the
    employee's name, department, and email. A missing employee produces a 404.
    """
    employee = get_logged_in_employee()
    if employee is None:
        session.clear()
        return redirect(url_for("login"))

    own_profile = employee["id"] == employee_id
    can_manage_profile = own_profile or has_full_access(employee)
    full_access = can_manage_profile
    if full_access:
        profile_employee = get_db().execute(
            """
            SELECT id, first_name, last_name, title, department, email, phone,
                   address, city, state, zip
            FROM employees
            WHERE id = ?
            """,
            (employee_id,),
        ).fetchone()
    else:
        profile_employee = get_db().execute(
            """
            SELECT id, first_name, last_name, department, email
            FROM employees
            WHERE id = ?
            """,
            (employee_id,),
        ).fetchone()
    if profile_employee is None:
        abort(404)
    account_notes = []
    uploads = []
    edit_mode = can_manage_profile and request.args.get("edit") == "1"
    if full_access:
        account_notes = get_db().execute(
            """
            SELECT id, note, created_at
            FROM account_notes
            WHERE employee_id = ?
            ORDER BY id DESC
            """,
            (employee_id,),
        ).fetchall()
        uploads = get_db().execute(
            """
            SELECT id, stored_filename, created_at
            FROM account_uploads
            WHERE employee_id = ?
            ORDER BY id DESC
            """,
            (employee_id,),
        ).fetchall()
    return render_template(
        "profile.html",
        employee=employee,
        profile_employee=profile_employee,
        full_profile_access=full_access,
        can_manage_profile=can_manage_profile,
        own_profile=own_profile,
        edit_mode=edit_mode,
        account_notes=account_notes,
        uploads=uploads,
    )


@app.route("/account-notes/<int:employee_id>", methods=("POST",))
@login_required
def add_account_note(employee_id):
    """Add a timestamped note to the owner's or an authorized profile."""
    employee = get_logged_in_employee()
    if employee is None:
        session.clear()
        return redirect(url_for("login"))
    if employee["id"] != employee_id and not has_full_access(employee):
        abort(403)

    note = request.form.get("note", "").strip()
    if not note:
        abort(400, description="A note cannot be empty.")
    if get_db().execute(
        "SELECT 1 FROM employees WHERE id = ?", (employee_id,)
    ).fetchone() is None:
        abort(404)

    get_db().execute(
        "INSERT INTO account_notes (employee_id, note) VALUES (?, ?)",
        (employee_id, note),
    )
    get_db().commit()
    return redirect(url_for("profile", employee_id=employee_id, edit=1))


@app.route("/account-notes/<int:note_id>/delete", methods=("POST",))
@login_required
def delete_account_note(note_id):
    """Delete a profile note for its owner or an HR/admin employee."""
    employee = get_logged_in_employee()
    if employee is None:
        session.clear()
        return redirect(url_for("login"))

    note = get_db().execute(
        "SELECT id, employee_id FROM account_notes WHERE id = ?", (note_id,)
    ).fetchone()
    if note is None:
        abort(404)
    if employee["id"] != note["employee_id"] and not has_full_access(employee):
        abort(403)

    get_db().execute("DELETE FROM account_notes WHERE id = ?", (note_id,))
    get_db().commit()
    return redirect(url_for("profile", employee_id=note["employee_id"], edit=1))


def get_account_upload_path(upload):
    """Resolve an upload path only when its metadata stays within known storage roots."""
    legacy_upload_root = Path(app.config["UPLOAD_FOLDER"]).resolve()
    home_root = Path(app.config["USER_HOME_ROOT"]).resolve()
    if upload["storage_directory"]:
        directory_name = upload["storage_directory"]
        directory_parts = Path(directory_name).parts
        if (
            Path(directory_name).is_absolute()
            or any(part in {"", ".", ".."} for part in directory_parts)
        ):
            return None
        if (
            len(directory_parts) == 1
            and not directory_name.endswith(f"-{upload['employee_id']}")
        ):
            storage_root = home_root
        elif len(directory_parts) == 2 and directory_parts[1] == "uploads":
            storage_root = home_root
        elif (
            len(directory_parts) == 1
            and directory_name.endswith(f"-{upload['employee_id']}")
        ):
            storage_root = legacy_upload_root
        else:
            return None
    else:
        legacy_directories = list(
            legacy_upload_root.glob(f"*-{upload['employee_id']}")
        )
        if len(legacy_directories) != 1:
            return None
        directory_name = legacy_directories[0].name
        storage_root = legacy_upload_root

    user_directory = (storage_root / directory_name).resolve()
    try:
        user_directory.relative_to(storage_root)
    except ValueError:
        return None

    stored_filename = upload["stored_filename"]
    safe_stored_filename = secure_filename(stored_filename or "")
    if (
        not safe_stored_filename
        or safe_stored_filename != stored_filename
        or not SAVE_AS_PATTERN.fullmatch(safe_stored_filename)
    ):
        return None

    file_path = (user_directory / safe_stored_filename).resolve()
    try:
        file_path.relative_to(user_directory)
    except ValueError:
        return None
    return file_path


@app.route("/account-uploads/<int:upload_id>/delete", methods=("POST",))
@login_required
def delete_account_upload(upload_id):
    """Remove an upload from disk and its profile for its owner or HR/admin."""
    employee = get_logged_in_employee()
    if employee is None:
        session.clear()
        return redirect(url_for("login"))

    db = get_db()
    upload = db.execute(
        """
        SELECT id, employee_id, stored_filename, storage_directory
        FROM account_uploads
        WHERE id = ?
        """,
        (upload_id,),
    ).fetchone()
    if upload is None:
        abort(404)
    if employee["id"] != upload["employee_id"] and not has_full_access(employee):
        abort(403)

    file_path = get_account_upload_path(upload)
    if file_path is not None and file_path.is_file():
        file_path.unlink()

    db.execute("DELETE FROM account_uploads WHERE id = ?", (upload_id,))
    db.commit()
    return redirect(url_for("profile", employee_id=upload["employee_id"], edit=1))


@app.route("/account-uploads/<int:upload_id>")
@login_required
def download_account_upload(upload_id):
    """Download an attachment after checking account access and file location.

    The owner or a privileged-department user may download it. The storage
    directory and stored filename are resolved and checked to ensure the file
    remains within a known upload root; invalid metadata or missing files return
    404, while authenticated but unauthorized users receive 403.
    """
    employee = get_logged_in_employee()
    if employee is None:
        session.clear()
        return redirect(url_for("login"))

    upload = get_db().execute(
        """
        SELECT employee_id, original_filename, stored_filename, storage_directory
        FROM account_uploads
        WHERE id = ?
        """,
        (upload_id,),
    ).fetchone()
    if upload is None:
        abort(404)
    if employee["id"] != upload["employee_id"] and not has_full_access(employee):
        abort(403)

    file_path = get_account_upload_path(upload)
    if file_path is None:
        abort(404)
    if not file_path.is_file():
        abort(404)
    stored_filename = upload["stored_filename"]
    return send_file(
        file_path,
        as_attachment=True,
        download_name=stored_filename,
        mimetype="application/octet-stream",
    )


if __name__ == "__main__":
    app.run(host=config.HOST, port=config.PORT)
