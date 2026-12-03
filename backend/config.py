"""All runtime configuration comes from environment variables (see ../.env.example)."""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

def _int(name, default):
    try: return int(os.getenv(name, default))
    except ValueError: return default

DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).resolve().parent / "data")).resolve()
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", DATA_DIR / "uploads")).resolve()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip() or f"sqlite:///{DATA_DIR / 'vendorflow.db'}"
TESSERACT_CMD = os.getenv("TESSERACT_CMD", "").strip()
MAX_UPLOAD_MB = _int("MAX_UPLOAD_MB", 10)
MAX_PDF_PAGES = _int("MAX_PDF_PAGES", 10)
OCR_TIMEOUT_S = _int("OCR_TIMEOUT_S", 60)
CORS_ORIGINS = [o.strip().rstrip("/") for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]
SMTP_HOST, SMTP_PORT = os.getenv("SMTP_HOST", ""), _int("SMTP_PORT", 587)
SMTP_USER, SMTP_PASS = os.getenv("SMTP_USER", ""), os.getenv("SMTP_PASS", "")
SMTP_FROM = os.getenv("SMTP_FROM", "noreply@vendorflow.local")

# ---- authentication (Clerk) ----
CLERK_ISSUER = os.getenv("CLERK_ISSUER", "").strip().rstrip("/")       # e.g. https://your-app.clerk.accounts.dev (Clerk dashboard > API keys > Frontend API URL)
CLERK_JWKS_URL = os.getenv("CLERK_JWKS_URL", "").strip()               # optional; defaults to <issuer>/.well-known/jwks.json
ADMIN_USER_IDS = {u.strip() for u in os.getenv("ADMIN_USER_IDS", "").split(",") if u.strip()}   # Clerk user ids allowed to review all submissions
AUTH_DISABLED = os.getenv("AUTH_DISABLED", "").lower() in ("1", "true", "yes")                  # local development only
