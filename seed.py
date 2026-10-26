"""Import employee and credential data from an Excel workbook into SQLite.

This command-line seeder reads the first worksheet, maps normalized headers to
the employees and credentials tables defined by schema.sql, and replaces their
existing contents in the configured database. It uses config.DATABASE and
requires openpyxl to read the workbook.
"""

import argparse
import sqlite3
from pathlib import Path

from openpyxl import load_workbook

from config import DATABASE


EMPLOYEE_COLUMNS = (
    "id",
    "first_name",
    "last_name",
    "phone",
    "email",
    "address",
    "city",
    "state",
    "zip",
    "team",
    "department",
    "title",
    "group1",
    "group2",
    "group3",
    "group4",
    "group5",
    "group6",
    "group7",
    "group8",
    "group9",
    "group10",
    "ou",
)
CREDENTIAL_COLUMNS = ("username", "password", "otp_secret")
# This workbook contains repeated ID ranges for later teams; only its first
# 802 data rows belong in this database.
DATA_ROWS_TO_IMPORT = 802
# Spreadsheet labels such as "OTP_Secret" and "Group 1" normalize to these
# database column names.
HEADER_ALIASES = {
    "otp_secret": "otp_secret",
    **{f"group_{number}": f"group{number}" for number in range(1, 11)},
}
REQUIRED_HEADERS = set(EMPLOYEE_COLUMNS) | set(CREDENTIAL_COLUMNS)


def normalize_header(value):
    normalized = "_".join(str(value or "").strip().lower().split())
    return HEADER_ALIASES.get(normalized, normalized)


def normalize_cell(value):
    """Trim cell values, keep blanks NULL, and avoid float-style integer text."""
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        return value or None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip() or None


def parse_employee_id(value):
    normalized = normalize_cell(value)
    if normalized is None:
        raise ValueError("missing employee id")
    try:
        return int(normalized)
    except ValueError as error:
        raise ValueError("employee id is not an integer") from error


def seed_database(xlsx_path):
    """Validate workbook headers, reload records, and report skipped rows."""
    workbook = load_workbook(xlsx_path, read_only=True, data_only=True)
    worksheet = workbook.worksheets[0]
    rows = worksheet.iter_rows(values_only=True)
    headers = next(rows, None)
    if headers is None:
        raise ValueError("the first worksheet is empty")

    header_indexes = {}
    for index, header in enumerate(headers):
        normalized = normalize_header(header)
        if normalized:
            header_indexes[normalized] = index

    missing_headers = sorted(REQUIRED_HEADERS - header_indexes.keys())
    if missing_headers:
        raise ValueError(f"missing required columns: {', '.join(missing_headers)}")

    schema_path = Path(__file__).with_name("schema.sql")
    connection = sqlite3.connect(DATABASE)
    loaded = 0
    skipped = []
    skipped_after_limit = 0
    first_row_after_limit = None
    last_row_after_limit = None
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(schema_path.read_text(encoding="utf-8"))
        # Delete dependent login rows first because credentials reference employees.
        connection.execute("DELETE FROM credentials")
        connection.execute("DELETE FROM employees")

        employee_sql = (
            f"INSERT INTO employees ({', '.join(EMPLOYEE_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in EMPLOYEE_COLUMNS)})"
        )
        credential_sql = (
            f"INSERT INTO credentials (employee_id, {', '.join(CREDENTIAL_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in range(len(CREDENTIAL_COLUMNS) + 1))})"
        )

        for row_number, row in enumerate(rows, start=2):
            if row_number > DATA_ROWS_TO_IMPORT + 1:
                # Count nonblank rows outside the import limit without reporting
                # duplicate IDs as individual insertion errors.
                if any(value is not None for value in row):
                    skipped_after_limit += 1
                    if first_row_after_limit is None:
                        first_row_after_limit = row_number
                    last_row_after_limit = row_number
                continue

            values = {
                column: normalize_cell(row[header_indexes[column]])
                if header_indexes[column] < len(row)
                else None
                for column in REQUIRED_HEADERS
            }
            if all(value is None for value in values.values()):
                skipped.append((row_number, "blank row"))
                continue

            try:
                # Keep a failed employee/credential pair from leaving half a row.
                connection.execute("SAVEPOINT seed_row")
                employee_id = parse_employee_id(values["id"])
                if values["username"] is None:
                    raise ValueError("missing username")

                employee_values = [employee_id]
                employee_values.extend(values[column] for column in EMPLOYEE_COLUMNS[1:])
                connection.execute(employee_sql, employee_values)
                connection.execute(
                    credential_sql,
                    [
                        employee_id,
                        values["username"],
                        values["password"],
                        values["otp_secret"],
                    ],
                )
                connection.execute("RELEASE SAVEPOINT seed_row")
                loaded += 1
            except (ValueError, sqlite3.IntegrityError) as error:
                connection.execute("ROLLBACK TO SAVEPOINT seed_row")
                connection.execute("RELEASE SAVEPOINT seed_row")
                skipped.append((row_number, str(error)))

        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
        workbook.close()

    print(f"Rows loaded: {loaded}")
    print(f"Rows skipped: {len(skipped) + skipped_after_limit}")
    for row_number, reason in skipped:
        print(f"  Row {row_number}: {reason}")
    if skipped_after_limit:
        print(
            f"  Rows {first_row_after_limit}-{last_row_after_limit}: "
            f"{skipped_after_limit} rows outside the first {DATA_ROWS_TO_IMPORT} data rows"
        )


def main():
    parser = argparse.ArgumentParser(description="Load HR users from an Excel workbook.")
    parser.add_argument("xlsx_path", nargs="?", default="./users.xlsx")
    args = parser.parse_args()
    seed_database(args.xlsx_path)


if __name__ == "__main__":
    main()
