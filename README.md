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
   export HR_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
   python app.py
   ```

   Keep the same `HR_SECRET_KEY` value for future launches so existing sessions
   remain valid. Do not commit the key to source control. The app refuses to
   start if the variable is missing. By default it listens on `0.0.0.0:5000`;
   configure the bind address and port with `HR_HOST` and `HR_PORT`.

## Data and access

Employee profile data is stored in `employees`; login data is stored separately in `credentials`. The login route is the only application route that queries `credentials`. Directory search and filters use employee data; employee profiles also show timestamped notes from `account_notes` and uploads from `account_uploads`. Directory search covers first name, last name, email, title, and department. Phone numbers containing ten digits are displayed as `(XXX)-XXX-XXXX`; other formats are left unchanged. The interface is branded AVEN HR PORTAL. Passwords and OTP secrets are stored as imported, and neither is shown in the UI.

Accounts with a nonblank Base32 OTP secret in `credentials.otp_secret` must enter a six-digit TOTP code after their password. Codes use the standard SHA-1, 30-second TOTP format, with a one-step clock-drift window in either direction. Accounts with a blank OTP secret continue to sign in with only their password. Add the existing secret to a compatible authenticator app to generate the codes.

On a profile, choose **Edit Profile** to add timestamped notes or upload files up to 5 MB. File and note remove buttons are shown only in edit mode. The Save as field accepts letters, numbers, periods, underscores, and hyphens; names are lowercased before saving, and existing files are not overwritten. Files of any type are stored outside the static web directory under `/home/<username>/`; the destination is checked to remain within that user's directory. Notes are stored in `account_notes`; upload metadata is stored in `account_uploads`. Notes and download links are shown on employee profiles, subject to access rules. Downloads are served as attachments from the authenticated download route rather than directly from the static directory. `HR_UPLOAD_FOLDER` is retained for resolving files uploaded by older versions.

Access is derived from the existing `employees.department` value; no role table or column is added. `Human Resources` maps to `hr`, while `Corporate Administration` and `Enterprise IT Services` map to `admin`; all three departments receive full-view access. Other users see only name, department, and email on other employees' profiles. Users can edit their own notes and upload their own files; privileged users can edit any employee's notes but may upload files only to their own account.
