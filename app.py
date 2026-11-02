"""Flask routes and request helpers for the AVEN HR Portal.

The app reads configuration from config.py and employee/login records from the
SQLite database created by seed.py. Templates are rendered server-side; only
the login route queries credentials, while directory, profile, and account
routes use employee-owned data and account-related tables.
"""

import os
import shutil
import sqlite3
from functools import wraps
from pathlib import Path
from uuid import uuid4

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


app = Flask(__name__)
app.config["SECRET_KEY"] = config.SECRET_KEY
app.config["DATABASE"] = str(config.DATABASE)
app.config["UPLOAD_FOLDER"] = str(config.UPLOAD_FOLDER)
app.config["MAX_CONTENT_LENGTH"] = config.MAX_CONTENT_LENGTH
PAGE_SIZE = 50
ALLOWED_UPLOAD_EXTENSIONS = {".jpeg", ".jpg", ".pdf", ".png", ".txt"}
DEPARTMENT_ROLES = {
    "human resources": "hr",
    "corporate administration": "admin",
    "enterprise it services": "admin",
}


def format_phone(phone):
    """Format ten-digit phone numbers, preserving values with other formats."""
    if phone is None:
        return None
    digits = "".join(character for character in str(phone) if character.isdigit())
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]})-{digits[3:6]}-{digits[6:]}"
    return phone


app.add_template_filter(format_phone, "phone")


def get_db():
    # Cache one connection for this request; close_db releases it afterward.
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        # Create new tables for existing databases without requiring a reset.
        schema_path = Path(__file__).with_name("schema.sql")
        g.db.executescript(schema_path.read_text(encoding="utf-8"))
        upload_columns = {
            row["name"] for row in g.db.execute("PRAGMA table_info(account_uploads)")
        }
        if "storage_directory" not in upload_columns:
            g.db.execute("ALTER TABLE account_uploads ADD COLUMN storage_directory TEXT")
            g.db.commit()
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def verify_password(stored_password, submitted_password):
    """Compare passwords; replace this function when password hashing is introduced."""
    return stored_password is not None and stored_password == submitted_password


def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if "employee_id" not in session:
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped_view


def get_logged_in_employee():
    return get_db().execute(
        """
        SELECT id, first_name, last_name, department
        FROM employees
        WHERE id = ?
        """,
        (session["employee_id"],),
    ).fetchone()


def get_role(employee):
    """Derive authorization from the existing department field."""
    department = (employee["department"] or "").strip().casefold()
    return DEPARTMENT_ROLES.get(department, "user")


def has_full_access(employee):
    """Return whether the employee's department grants full-view permissions."""
    return get_role(employee) in {"hr", "admin"}


@app.route("/", methods=("GET", "POST"))
def login():
    """Authenticate against credentials and start a session."""
    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        credential = get_db().execute(
            """
            SELECT employee_id, username, password
            FROM credentials
            WHERE username = ?
            """,
            (username,),
        ).fetchone()
        if credential and verify_password(credential["password"], password):
            session.clear()
            session["employee_id"] = credential["employee_id"]
            session["username"] = credential["username"]
            return redirect(url_for("directory"))
        error = "Invalid username or password"
    return render_template("login.html", error=error)


@app.route("/logout")
def logout():
    """Clear the current session and return to login."""
    session.clear()
    return redirect(url_for("login"))


@app.route("/directory")
@login_required
def directory():
    """Show searchable, filterable, paginated employee records."""
    db = get_db()
    employee = get_logged_in_employee()
    if employee is None:
        session.clear()
        return redirect(url_for("login"))

    full_access = has_full_access(employee)
    search = request.args.get("q", "").strip()
    department_filter = request.args.get("department", "").strip()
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
                   e.email, e.phone, p.notes
            FROM employees AS e
            LEFT JOIN account_profiles AS p ON p.employee_id = e.id
            {where_clause}
            ORDER BY e.last_name COLLATE NOCASE, e.first_name COLLATE NOCASE, e.id
            LIMIT ? OFFSET ?
            """,
            [*parameters, PAGE_SIZE, (page - 1) * PAGE_SIZE],
        ).fetchall()
        employee_ids = [person["id"] for person in employees]
        files_by_employee = {}
        if employee_ids:
            placeholders = ", ".join("?" for _ in employee_ids)
            uploads = db.execute(
                f"""
                SELECT id, employee_id, original_filename
                FROM account_uploads
                WHERE employee_id IN ({placeholders})
                ORDER BY id DESC
                """,
                employee_ids,
            ).fetchall()
            for upload in uploads:
                files_by_employee.setdefault(upload["employee_id"], []).append(upload)
    else:
        employees = db.execute(
            f"""
            SELECT e.id, e.first_name, e.last_name, e.department, e.email
            FROM employees AS e
            {where_clause}
            ORDER BY e.last_name COLLATE NOCASE, e.first_name COLLATE NOCASE, e.id
            LIMIT ? OFFSET ?
            """,
            [*parameters, PAGE_SIZE, (page - 1) * PAGE_SIZE],
        ).fetchall()
        files_by_employee = {}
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
        files_by_employee=files_by_employee,
        directory_full_access=full_access,
        departments=departments,
        search=search,
        department_filter=department_filter,
        page=page,
        page_count=page_count,
        total=total,
    )


@app.route("/account", methods=("GET", "POST"))
@app.route("/account/<int:target_employee_id>", methods=("GET", "POST"))
@login_required
def edit_account(target_employee_id=None):
    """Edit own notes and uploads, or let privileged users edit others' notes."""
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
    profile = get_db().execute(
        "SELECT notes FROM account_profiles WHERE employee_id = ?",
        (target_employee_id,),
    ).fetchone()
    notes = profile["notes"] if profile is not None else ""
    if request.method == "POST":
        notes = request.form.get("notes", "")
        uploaded_file = request.files.get("file")
        original_filename = uploaded_file.filename if uploaded_file else ""
        safe_filename = secure_filename(original_filename or "")
        extension = Path(safe_filename).suffix.lower() if safe_filename else ""

        if original_filename and not is_owner:
            abort(403)
        if original_filename and (not safe_filename or extension not in ALLOWED_UPLOAD_EXTENSIONS):
            message = "Choose a file with an allowed extension: PDF, JPEG, PNG, or TXT."
            status_code = 400
        else:
            stored_path = None
            user_directory = None
            if safe_filename:
                username = session.get("username")
                safe_username = secure_filename(username or "")
                if not safe_username:
                    session.clear()
                    return redirect(url_for("login"))
                # Both path components are generated or server-derived, never
                # taken as a storage path from the incoming request.
                upload_root = Path(app.config["UPLOAD_FOLDER"]).resolve()
                user_directory = upload_root / f"{safe_username}-{target_employee_id}"
                user_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                user_directory = user_directory.resolve()
                # Check resolved containment before changing permissions or writing.
                user_directory.relative_to(upload_root)
                os.chmod(user_directory, 0o700)

                stored_filename = f"{uuid4().hex}{extension}"
                stored_path = user_directory / stored_filename
                file_descriptor = os.open(
                    stored_path,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    0o600,
                )
                try:
                    with os.fdopen(file_descriptor, "wb") as destination:
                        shutil.copyfileobj(uploaded_file.stream, destination)
                except OSError:
                    stored_path.unlink(missing_ok=True)
                    raise

            db = get_db()
            try:
                db.execute(
                    """
                    INSERT INTO account_profiles (employee_id, notes)
                    VALUES (?, ?)
                    ON CONFLICT(employee_id) DO UPDATE SET notes = excluded.notes
                    """,
                    (target_employee_id, notes),
                )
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
                            stored_path.name,
                            user_directory.name,
                        ),
                    )
                db.commit()
            except sqlite3.Error:
                db.rollback()
                if stored_path is not None:
                    stored_path.unlink(missing_ok=True)
                raise
            message = "Your account changes have been saved."

    files = get_db().execute(
        """
        SELECT original_filename, created_at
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
        notes=notes,
        files=files,
    ), status_code


@app.route("/user/<int:employee_id>")
@login_required
def profile(employee_id):
    """Show full profile data only to the owner or a privileged department."""
    employee = get_logged_in_employee()
    if employee is None:
        session.clear()
        return redirect(url_for("login"))

    full_access = employee["id"] == employee_id or has_full_access(employee)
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
    account_notes = None
    uploads = []
    if full_access:
        account_profile = get_db().execute(
            "SELECT notes FROM account_profiles WHERE employee_id = ?",
            (employee_id,),
        ).fetchone()
        uploads = get_db().execute(
            """
            SELECT id, original_filename, created_at
            FROM account_uploads
            WHERE employee_id = ?
            ORDER BY id DESC
            """,
            (employee_id,),
        ).fetchall()
        account_notes = account_profile["notes"] if account_profile else None
    return render_template(
        "profile.html",
        employee=employee,
        profile_employee=profile_employee,
        full_profile_access=full_access,
        can_edit_notes=full_access,
        account_notes=account_notes,
        uploads=uploads,
    )


@app.route("/account-uploads/<int:upload_id>")
@login_required
def download_account_upload(upload_id):
    """Send a file only to its owner or a privileged department user."""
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

    upload_root = Path(app.config["UPLOAD_FOLDER"]).resolve()
    if upload["storage_directory"]:
        directory_name = upload["storage_directory"]
    else:
        # Older upload rows predate the stored directory field. Their original
        # directories were named with the employee ID as the final component.
        legacy_directories = list(upload_root.glob(f"*-{upload['employee_id']}"))
        if len(legacy_directories) != 1:
            abort(404)
        directory_name = legacy_directories[0].name

    if Path(directory_name).name != directory_name:
        abort(404)
    if not directory_name.endswith(f"-{upload['employee_id']}"):
        abort(404)
    user_directory = (upload_root / directory_name).resolve()
    try:
        user_directory.relative_to(upload_root)
    except ValueError:
        abort(404)

    stored_filename = upload["stored_filename"]
    safe_stored_filename = secure_filename(stored_filename or "")
    extension = Path(safe_stored_filename).suffix.lower()
    if (
        not safe_stored_filename
        or safe_stored_filename != stored_filename
        or extension not in ALLOWED_UPLOAD_EXTENSIONS
    ):
        abort(404)

    file_path = (user_directory / safe_stored_filename).resolve()
    try:
        file_path.relative_to(user_directory)
    except ValueError:
        abort(404)
    if not file_path.is_file():
        abort(404)
    return send_file(
        file_path,
        as_attachment=True,
        download_name=upload["original_filename"],
        mimetype="application/octet-stream",
    )


if __name__ == "__main__":
    app.run(host=config.HOST, port=config.PORT)
