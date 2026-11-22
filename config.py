"""Central runtime configuration for the Flask app and seed script.

Environment variables configure the session key, legacy upload directory, and
server bind settings; the database path and user-home root are fixed.
"""

import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
SECRET_KEY = "youshouldreallychangeme" #os.environ.get("HR_SECRET_KEY")
DATABASE = BASE_DIR / "hr.db"
UPLOAD_FOLDER = Path(os.environ.get("HR_UPLOAD_FOLDER", BASE_DIR / "uploads"))
USER_HOME_ROOT = Path("/home")
MAX_CONTENT_LENGTH = 5 * 1024 * 1024
SESSION_COOKIE_SAMESITE = "None"
HOST = os.environ.get("HR_HOST", "0.0.0.0")
PORT = int(os.environ.get("HR_PORT", "5000"))
