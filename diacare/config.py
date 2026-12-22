"""Settings. Everything has a working default, so there is nothing to edit before the first run.

Optional environment variables:
  DIACARE_DATA_DIR       where the database and uploads live (default: <project>/instance)
  DIACARE_SECRET_KEY     session signing key (default: generated once into the data folder)
  DIACARE_HTTPS=1        mark the session cookie Secure when served behind HTTPS
  DIACARE_FHIR_BASE_URL  FHIR server used for imports (default: the public SMART sandbox)
"""
from __future__ import annotations

import os
import secrets
from pathlib import Path

APP_NAME = "DiaCare AI"
APP_VERSION = "1.0.0"

BASE_DIR = Path(__file__).resolve().parent.parent
MODEL_PATH = BASE_DIR / "ml" / "model" / "model.json"
EVALUATION_PATH = BASE_DIR / "ml" / "model" / "evaluation.json"
THRESHOLDS_PATH = Path(__file__).resolve().parent / "clinical" / "thresholds.json"
APK_PATH = BASE_DIR / "dist" / "DiaCare_AI.apk"      # the Android app, built by scripts\build_apk.bat
APP_USER_AGENT_MARK = "DiaCareApp/"                  # the Android app adds this to its User-Agent

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_UPLOADS = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}

LOCKOUT_THRESHOLD = 5      # wrong passwords in a row before the account is locked
LOCKOUT_MINUTES = 15
SESSION_HOURS = 12
PASSWORD_MIN_LENGTH = 8

DEFAULT_FHIR_BASE_URL = "https://launch.smarthealthit.org/v/r4/fhir"

DEMO_PASSWORD = "Demo@1234"
DEMO_ACCOUNTS = [
    ("admin@diacare.demo", "admin"),
    ("doctor@diacare.demo", "doctor"),
    ("patient@diacare.demo", "patient"),
]


def default_data_dir() -> Path:
    return Path(os.environ.get("DIACARE_DATA_DIR") or (BASE_DIR / "instance"))


def load_secret_key(data_dir: Path) -> str:
    """Return the session signing key, creating a random one on first use."""
    env = os.environ.get("DIACARE_SECRET_KEY")
    if env:
        return env
    key_file = data_dir / "secret_key"
    if key_file.exists():
        key = key_file.read_text(encoding="ascii").strip()
        if len(key) >= 32:
            return key
    key = secrets.token_hex(32)
    key_file.write_text(key, encoding="ascii")
    return key


def fhir_base_url() -> str:
    return (os.environ.get("DIACARE_FHIR_BASE_URL") or DEFAULT_FHIR_BASE_URL).rstrip("/")
