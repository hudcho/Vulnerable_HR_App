"""Central runtime configuration for the Flask app and seed script.

Environment variables can override the session key and server bind settings;
the SQLite database path is anchored to this project directory.
"""

import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
# Set HR_SECRET_KEY in deployed environments instead of using the local default.
SECRET_KEY = os.environ.get("HR_SECRET_KEY", "change-this-secret-key")
DATABASE = BASE_DIR / "hr.db"
HOST = os.environ.get("HR_HOST", "0.0.0.0")
PORT = int(os.environ.get("HR_PORT", "5000"))
