import datetime as dt, logging, os, re, smtplib, uuid
from contextlib import asynccontextmanager
from email.message import EmailMessage
from typing import Optional

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import JSON, Float, ForeignKey, Text, UniqueConstraint, create_engine, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Mapped, Session, declarative_base, mapped_column, sessionmaker

import config
from auth import User, current_user, startup_check
from extract import ALLOWED_KINDS, extract_document, sniff_kind, tesseract_status
from validation import DOC_TYPES, REQUIRED, STATES, classify, decide, validate

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("vendorflow")

# ---------------- database ----------------
db_url = config.DATABASE_URL
if db_url.startswith("postgres://"): db_url = "postgresql://" + db_url[len("postgres://"):]
engine = create_engine(db_url, connect_args={"check_same_thread": False} if db_url.startswith("sqlite") else {}, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
Base = declarative_base()
now = lambda: dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)

class Vendor(Base):
    __tablename__ = "vendors"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[str] = mapped_column(unique=True, index=True)   # Clerk user id
    email: Mapped[str]
    name: Mapped[str]

class Submission(Base):
    __tablename__ = "submissions"
    __table_args__ = (UniqueConstraint("vendor_id", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    vendor_id: Mapped[int] = mapped_column(ForeignKey("vendors.id"), index=True)
    version: Mapped[int]
    form: Mapped[dict] = mapped_column(JSON)            # full values; API responses mask sensitive fields
    status: Mapped[str] = mapped_column(default="Processing")
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[dt.datetime] = mapped_column(default=now)

class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("submissions.id"), index=True)
    doc_type: Mapped[str]
    filename: Mapped[str]                                # sanitised display name only
    stored_name: Mapped[str]                             # random name inside UPLOAD_DIR
    detected: Mapped[Optional[str]]
    classification: Mapped[str] = mapped_column(default="unknown")
    ex_status: Mapped[str] = mapped_column(default="ok")
    ex_method: Mapped[str] = mapped_column(default="")
    ex_conf: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ex_message: Mapped[str] = mapped_column(Text, default="")
    text: Mapped[str] = mapped_column(Text, default="")  # extracted text, kept so resubmissions can be re-validated; never logged or returned

class Result(Base):
    __tablename__ = "validation_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("submissions.id"), index=True)
    check: Mapped[str] = mapped_column("check_name")   # "check" is an SQL reserved word
    status: Mapped[str]
    message: Mapped[str]

def init_db():
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    if db_url.startswith("sqlite"): config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(engine)

@asynccontextmanager
async def lifespan(_):
    startup_check()
    init_db()
    ok, msg = tesseract_status()
    (log.info if ok else log.warning)("OCR: %s", msg)
    yield

app = FastAPI(title="VendorFlow", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_methods=["GET", "POST"], allow_headers=["*"])

def get_db():
    db = SessionLocal()
    try: yield db
    finally: db.close()

# ---------------- helpers ----------------
FIELD_KEYS = list(REQUIRED)
SENSITIVE = ("pan", "gstin", "account_number")
EXT = {"pdf": "pdf", "png": "png", "jpeg": "jpg", "txt": "txt"}

def mask(v: str) -> str: return "*" * max(len(v) - 4, 0) + v[-4:] if v else ""
def mask_email(v: str) -> str:
    u, _, d = v.partition("@"); return (u[:1] + "***@" + d) if d else mask(v)
def safe_name(n: str) -> str: return re.sub(r"[^\w.\- ]", "_", os.path.basename(n or "file"))[:80] or "file"

def send_mail(to, subject, body):
    if not config.SMTP_HOST:
        log.info("SMTP not configured; email to vendor not sent (subject: %s)", subject); return
    try:
        m = EmailMessage(); m["To"], m["From"], m["Subject"] = to, config.SMTP_FROM, subject; m.set_content(body)
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15) as s:
            s.starttls()
            if config.SMTP_USER: s.login(config.SMTP_USER, config.SMTP_PASS)
            s.send_message(m)
    except (smtplib.SMTPException, OSError) as e:
        log.error("email failed: %s", type(e).__name__)      # never crashes a submission

def form_data(company_name: str = Form(""), contact_email: str = Form(""), registered_state: str = Form(""), pan: str = Form(""),
              gstin: str = Form(""), bank_name: str = Form(""), account_holder: str = Form(""), account_number: str = Form(""), ifsc: str = Form("")):
    d = {k: v.strip() for k, v in dict(company_name=company_name, contact_email=contact_email, registered_state=registered_state, pan=pan, gstin=gstin,
         bank_name=bank_name, account_holder=account_holder, account_number=account_number, ifsc=ifsc).items()}
    if any(len(v) > 200 for v in d.values()): raise HTTPException(422, "Each field must be 200 characters or fewer.")
    return d

def upload_files(incorporation: Optional[UploadFile] = File(None), pan_doc: Optional[UploadFile] = File(None),
                 gst: Optional[UploadFile] = File(None), bank: Optional[UploadFile] = File(None)):
    """Reads and checks uploads (size, content type) before anything is written to the database."""
    staged, limit = {}, config.MAX_UPLOAD_MB * 1024 * 1024
    for t, up in (("incorporation", incorporation), ("pan", pan_doc), ("gst", gst), ("bank", bank)):
        if up is None or not up.filename: continue
        data, label = up.file.read(limit + 1), DOC_TYPES[t]
        if not data: raise HTTPException(400, f"The file for {label} is empty.")
        if len(data) > limit: raise HTTPException(413, f"The file for {label} is larger than {config.MAX_UPLOAD_MB} MB.")
        kind = sniff_kind(data)
        if kind not in ALLOWED_KINDS: raise HTTPException(415, f"The file for {label} is not a supported type. Upload a PDF, JPG, PNG or TXT file.")
        staged[t] = (data, kind, safe_name(up.filename))
    return staged

def run_submission(db: Session, form: dict, staged: dict, carry: bool, owner_id: str, bg: BackgroundTasks):
    saved = []
    try:
        vendor = db.query(Vendor).filter_by(owner_id=owner_id).first()
        if not vendor:
            vendor = Vendor(owner_id=owner_id, email=form["contact_email"].lower(), name=form["company_name"]); db.add(vendor); db.flush()
        vendor.name = form["company_name"]
        latest = db.query(Submission).filter_by(vendor_id=vendor.id).order_by(Submission.version.desc()).first()
        sub = Submission(vendor_id=vendor.id, version=(latest.version + 1) if latest else 1, form=form)
        db.add(sub); db.flush()
        for t in DOC_TYPES:
            if t in staged:
                data, kind, fname = staged[t]
                stored = f"{uuid.uuid4().hex}.{EXT[kind]}"
                path = config.UPLOAD_DIR / stored
                path.write_bytes(data); saved.append(path)
                ex = extract_document(path)
                dtype, cls, _ = classify(ex.text) if ex.ok else (None, "unknown", {})
                db.add(Document(submission_id=sub.id, doc_type=t, filename=fname, stored_name=stored, detected=dtype, classification=cls,
                                ex_status=ex.status, ex_method=ex.method, ex_conf=ex.confidence, ex_message=ex.message, text=ex.text))
            elif carry and latest:            # keep the earlier document when it was not replaced
                old = db.query(Document).filter_by(submission_id=latest.id, doc_type=t).first()
                if old:
                    db.add(Document(submission_id=sub.id, doc_type=t, filename=old.filename, stored_name=old.stored_name, detected=old.detected,
                                    classification=old.classification, ex_status=old.ex_status, ex_method=old.ex_method, ex_conf=old.ex_conf,
                                    ex_message=old.ex_message, text=old.text))
        db.flush()
        docs = {d.doc_type: {"text": d.text, "status": d.ex_status, "confidence": d.ex_conf, "message": d.ex_message}
                for d in db.query(Document).filter_by(submission_id=sub.id)}
        results = validate(form, docs)
        for r in results: db.add(Result(submission_id=sub.id, **r))
        sub.status, sub.reasons = decide(results)
        db.commit()
    except IntegrityError:
        db.rollback(); [p.unlink(missing_ok=True) for p in saved]
        raise HTTPException(409, "Another submission for this vendor was saved at the same time. Please try again.")
    except (SQLAlchemyError, OSError):
        db.rollback(); [p.unlink(missing_ok=True) for p in saved]
        log.exception("submission failed")
        raise HTTPException(500, "The submission could not be saved. Please try again.")
    log.info("submission %s v%s -> %s", sub.id, sub.version, sub.status)
    bullets = "\n".join(f"- {m}" for m in sub.reasons)
    bg.add_task(send_mail, form["contact_email"], f"Vendor onboarding: {sub.status}",
                f"Hello,\n\nYour submission #{sub.id} (version {sub.version}) for {form['company_name']} is {sub.status}.\n\n{bullets}\n\nThe VendorFlow team")
    return sub

def out(db: Session, s: Submission, detail=False):
    d = {"id": s.id, "vendor_id": s.vendor_id, "vendor_name": s.form.get("company_name", ""), "version": s.version, "status": s.status,
         "reasons": s.reasons, "created_at": s.created_at.isoformat() + "Z"}
    if detail:
        f = dict(s.form)
        for k in SENSITIVE: f[k] = mask(f.get(k, ""))
        f["contact_email"] = mask_email(f.get("contact_email", ""))
        d["form"] = f
        d["documents"] = [{"type": x.doc_type, "filename": x.filename, "detected": x.detected, "classification": x.classification,
                           "extraction_status": x.ex_status, "extraction_method": x.ex_method, "extraction_message": x.ex_message}
                          for x in db.query(Document).filter_by(submission_id=s.id)]
        d["history"] = [{"id": h.id, "version": h.version, "status": h.status, "created_at": h.created_at.isoformat() + "Z"}
                        for h in db.query(Submission).filter_by(vendor_id=s.vendor_id).order_by(Submission.version)]
    return d

# ---------------- routes ----------------
@app.get("/health")
def health(db: Session = Depends(get_db)):
    try: db.execute(text("select 1"))
    except SQLAlchemyError:
        raise HTTPException(503, "Database unavailable")
    ok, msg = tesseract_status()
    return {"status": "ok" if ok else "degraded", "database": "ok", "ocr": {"available": ok, "message": msg}}

@app.get("/meta")
def meta():
    return {"states": sorted(STATES.values()), "doc_types": DOC_TYPES, "max_upload_mb": config.MAX_UPLOAD_MB, "allowed_extensions": ["pdf", "jpg", "jpeg", "png", "txt"]}

def load_visible(db: Session, user: User, sid: int) -> Submission:
    """Owners see their own submissions, admins see all. Others get 404 (not 403) so ids cannot be probed."""
    s = db.get(Submission, sid)
    v = db.get(Vendor, s.vendor_id) if s else None
    if not s or (not user.is_admin and v.owner_id != user.id): raise HTTPException(404, "Submission not found")
    return s

def detail(db: Session, s: Submission, user: User):
    d = out(db, s, True)
    d["can_resubmit"] = db.get(Vendor, s.vendor_id).owner_id == user.id and d["history"][-1]["id"] == s.id
    return d

@app.get("/me")
def me(user: User = Depends(current_user)): return {"id": user.id, "is_admin": user.is_admin}

@app.post("/submissions")
def create(bg: BackgroundTasks, form: dict = Depends(form_data), staged: dict = Depends(upload_files),
           user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not form["company_name"] or not form["contact_email"]: raise HTTPException(422, "Company name and contact email are required.")
    return detail(db, run_submission(db, form, staged, False, user.id, bg), user)

@app.post("/submissions/{sid}/resubmit")
def resubmit(sid: int, bg: BackgroundTasks, form: dict = Depends(form_data), staged: dict = Depends(upload_files),
             user: User = Depends(current_user), db: Session = Depends(get_db)):
    prev = load_visible(db, user, sid)
    if db.get(Vendor, prev.vendor_id).owner_id != user.id: raise HTTPException(404, "Submission not found")   # only the vendor resubmits
    latest = db.query(Submission).filter_by(vendor_id=prev.vendor_id).order_by(Submission.version.desc()).first()
    form["contact_email"] = latest.form["contact_email"]                      # vendor identity is fixed
    for k in SENSITIVE:                                                       # an unchanged masked value means "keep the stored one"
        if form[k].startswith("*"): form[k] = latest.form.get(k, "")
    if not form["company_name"]: raise HTTPException(422, "Company name is required.")
    return detail(db, run_submission(db, form, staged, True, user.id, bg), user)

@app.get("/submissions")
def list_all(limit: int = 200, user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = db.query(Submission)
    if not user.is_admin: q = q.join(Vendor, Vendor.id == Submission.vendor_id).filter(Vendor.owner_id == user.id)
    return [out(db, s) for s in q.order_by(Submission.id.desc()).limit(max(1, min(limit, 500)))]

@app.get("/submissions/{sid}")
def get_one(sid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return detail(db, load_visible(db, user, sid), user)

@app.get("/submissions/{sid}/results")
def results(sid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    load_visible(db, user, sid)
    return [{"check": r.check, "status": r.status, "message": r.message} for r in db.query(Result).filter_by(submission_id=sid).order_by(Result.id)]
