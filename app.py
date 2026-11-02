"""Flask routes and request helpers for the AVEN HR Portal.

The app reads configuration from config.py and employee/login records from the
SQLite database created by seed.py. Templates are rendered server-side; only
the login route queries credentials, while directory and profile routes query
employees.
"""

import sqlite3
from functools import wraps
from pathlib import Path

from flask import Flask, abort, g, redirect, render_template, request, session, url_for

import config


app = Flask(__name__)
app.config["SECRET_KEY"] = config.SECRET_KEY
app.config["DATABASE"] = str(config.DATABASE)
PAGE_SIZE = 50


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
        SELECT id, first_name, last_name
        FROM employees
        WHERE id = ?
        """,
        (session["employee_id"],),
    ).fetchone()


@app.route("/", methods=("GET", "POST"))
def login():
    """Authenticate against credentials and start a session."""
    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        credential = get_db().execute(
            """
            SELECT employee_id, password
            FROM credentials
            WHERE username = ?
            """,
            (username,),
        ).fetchone()
        if credential and verify_password(credential["password"], password):
            session.clear()
            session["employee_id"] = credential["employee_id"]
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

    search = request.args.get("q", "").strip()
    department_filter = request.args.get("department", "").strip()
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        page = 1

    conditions = []
    parameters = []
    if search:
        searchable = (
            "first_name",
            "last_name",
            "email",
            "title",
            "department",
        )
        conditions.append(
            "(" + " OR ".join(f"LOWER({column}) LIKE LOWER(?)" for column in searchable) + ")"
        )
        parameters.extend([f"%{search}%"] * len(searchable))
    if department_filter:
        conditions.append("department = ?")
        parameters.append(department_filter)

    # SQL fragments are built only from fixed column names; user input stays in
    # the bound parameters list for both the count and page queries.
    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    total = db.execute(
        f"SELECT COUNT(*) FROM employees {where_clause}",
        parameters,
    ).fetchone()[0]
    page_count = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    # Clamp out-of-range requests so pagination always renders a valid page.
    page = min(page, page_count)
    employees = db.execute(
        f"""
        SELECT id, first_name, last_name, title, department, email, phone
        FROM employees
        {where_clause}
        ORDER BY last_name COLLATE NOCASE, first_name COLLATE NOCASE, id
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
        departments=departments,
        search=search,
        department_filter=department_filter,
        page=page,
        page_count=page_count,
        total=total,
    )


@app.route("/account", methods=("GET", "POST"))
@login_required
def edit_account():
    """Save and display the logged-in employee's account notes."""
    employee = get_logged_in_employee()
    if employee is None:
        session.clear()
        return redirect(url_for("login"))

    message = None
    if request.method == "POST":
        notes = request.form.get("notes", "")
        get_db().execute(
            """
            INSERT INTO account_profiles (employee_id, notes)
            VALUES (?, ?)
            ON CONFLICT(employee_id) DO UPDATE SET notes = excluded.notes
            """,
            (employee["id"], notes),
        )
        get_db().commit()
        message = "Your account notes have been saved."
    else:
        notes = ""

    profile = get_db().execute(
        "SELECT notes FROM account_profiles WHERE employee_id = ?",
        (employee["id"],),
    ).fetchone()
    if request.method == "GET" and profile is not None:
        notes = profile["notes"] or ""

    return render_template(
        "edit_account.html",
        employee=employee,
        message=message,
        notes=notes,
    )


@app.route("/user/<int:employee_id>")
@login_required
def profile(employee_id):
    """Show an employee profile without accessing credential data."""
    employee = get_logged_in_employee()
    if employee is None:
        session.clear()
        return redirect(url_for("login"))

    profile_employee = get_db().execute(
        """
        SELECT id, first_name, last_name, title, department, email, phone,
               address, city, state, zip
        FROM employees
        WHERE id = ?
        """,
        (employee_id,),
    ).fetchone()
    if profile_employee is None:
        abort(404)
    return render_template(
        "profile.html",
        employee=employee,
        profile_employee=profile_employee,
    )


if __name__ == "__main__":
    app.run(host=config.HOST, port=config.PORT)
