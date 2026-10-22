import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
SECRET_KEY = os.environ.get("HR_SECRET_KEY", "change-this-secret-key")
DATABASE = BASE_DIR / "hr.db"
HOST = os.environ.get("HR_HOST", "0.0.0.0")
PORT = int(os.environ.get("HR_PORT", "5000"))
