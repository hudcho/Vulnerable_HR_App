"""Central runtime configuration for the Flask app and seed script.

Environment variables can override the session key, legacy upload directory,
user-home root, and server bind settings; the database path is project-relative.
"""

import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
# Set HR_SECRET_KEY in deployed environments instead of using the local default.
SECRET_KEY = os.environ.get("HR_SECRET_KEY", "change-this-secret-key")
DATABASE = BASE_DIR / "hr.db"
UPLOAD_FOLDER = Path(os.environ.get("HR_UPLOAD_FOLDER", BASE_DIR / "uploads"))
USER_HOME_ROOT = Path(os.environ.get("HR_USER_HOME_ROOT", "/home"))
MAX_CONTENT_LENGTH = 5 * 1024 * 1024
HOST = os.environ.get("HR_HOST", "0.0.0.0")
PORT = int(os.environ.get("HR_PORT", "5000"))
