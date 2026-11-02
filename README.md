# AVEN HR PORTAL

This guide covers setup and operation of the Flask app in `app.py`, the SQLite
tables in `schema.sql`, and the workbook import command in `seed.py`.

A small server-rendered employee directory built with Python 3, Flask, SQLite, and openpyxl. The application has no front-end build step or external asset dependencies.

## Setup

1. Create and activate a Python 3 virtual environment.
2. Install the dependencies:

   ```sh
   pip install -r requirements.txt
   ```

3. Place `users.xlsx` in the project directory, or provide its path when seeding:

   ```sh
   python seed.py
   # or
   python seed.py /path/to/users.xlsx
   ```

   The first worksheet must contain a header row named for the spreadsheet fields: `id`, `password`, `OTP secret`, `first name`, `last name`, `username`, `phone`, `email`, `address`, `city`, `state`, `zip`, `team`, `department`, `title`, `group 1` through `group 10`, and `OU`. Header matching ignores case and whitespace. The seed script creates `hr.db` from `schema.sql` when needed, then replaces the existing employee and credential records. It imports only the first 802 data rows after the header and reports later rows as skipped. Blank cells are stored as `NULL`; numeric phone and ZIP values are stored as text.

4. Start the app:

   ```sh
   python app.py
   ```

   By default it listens on `0.0.0.0:5000`. Configure the bind address, port, and Flask session key with `HR_HOST`, `HR_PORT`, and `HR_SECRET_KEY`.

## Data and access

Employee profile data is stored in `employees`; login data is stored separately in `credentials`. The login route is the only application route that queries `credentials`. Directory search and filters use employee data; employee profiles also show the employee's notes and uploads from `account_profiles` and `account_uploads`. Directory search covers first name, last name, email, title, and department. Phone numbers containing ten digits are displayed as `(XXX)-XXX-XXXX`; other formats are left unchanged. The interface is branded AVEN HR PORTAL. Passwords and OTP secrets are stored as imported, and neither is shown in the UI.

Signed-in users can save free-text notes and upload PDF, JPEG, PNG, or TXT files up to 5 MB on the Edit Account page. The Save as field accepts letters, numbers, periods, underscores, and hyphens; names are lowercased before saving, the extension must match the selected file, and existing files are not overwritten. Files are stored outside the static web directory under `/home/<username>/uploads/` by default; `HR_USER_HOME_ROOT` can change the home-directory root for deployments or tests. Notes are stored in `account_profiles`; upload metadata is stored in `account_uploads`. Notes and download links are shown on employee profiles, subject to access rules. Downloads are served as attachments from the authenticated download route rather than directly from the static directory. `HR_UPLOAD_FOLDER` is retained for resolving files uploaded by older versions.

Access is derived from the existing `employees.department` value; no role table or column is added. `Human Resources` maps to `hr`, while `Corporate Administration` and `Enterprise IT Services` map to `admin`; all three departments receive full-view access. Other users see only name, department, and email on other employees' profiles. Users can edit their own notes and upload their own files; privileged users can edit any employee's notes but may upload files only to their own account.
