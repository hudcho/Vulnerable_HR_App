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

Employee profile data is stored in `employees`; login data is stored separately in `credentials`. The login route is the only application route that queries `credentials`. Directory search, filters, and employee profiles use only `employees`; directory search covers first name, last name, email, title, and department. Phone numbers containing ten digits are displayed as `(XXX)-XXX-XXXX`; other formats are left unchanged. The interface is branded AVEN HR PORTAL. Passwords and OTP secrets are stored as imported, and neither is shown in the UI.

Signed-in users can save free-text notes on the Edit Account page. Notes are stored in the `account_profiles` table associated with the employee ID.
