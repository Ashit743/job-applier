from pathlib import Path
import os
import re
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data"))).resolve()
RESUMES_DIR = DATA_DIR / "resumes"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(DATA_DIR / 'job_applier.db').as_posix()}")

ALLOWED_RESUME_EXTENSIONS = {".pdf", ".doc", ".docx", ".txt", ".md"}
MAX_RESUME_BYTES = 10 * 1024 * 1024  # 10 MB

APP_HOST = os.getenv("APP_HOST", "127.0.0.1")
APP_PORT = int(os.getenv("APP_PORT", "8000"))

ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
]
_PINNED_EXTENSION_ID = os.getenv("ALLOWED_EXTENSION_ID", "").strip().lower()
CHROME_EXTENSION_ORIGIN_REGEX = (
    rf"^chrome-extension://{re.escape(_PINNED_EXTENSION_ID)}$"
    if re.fullmatch(r"[a-p]{32}", _PINNED_EXTENSION_ID)
    else r"^chrome-extension://[a-p]{32}$"
)


def ensure_data_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    RESUMES_DIR.mkdir(parents=True, exist_ok=True)
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
