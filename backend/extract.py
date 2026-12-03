"""Document text extraction: text PDFs, scanned PDFs, images (JPG/PNG), TXT.

Never raises for bad input; returns an Extraction whose `status` says what happened:
  ok | empty_file | unsupported | corrupt | encrypted | ocr_unavailable | ocr_failed
An OCR/extraction failure means "could not read", never "document is invalid".
Logs contain statuses and counts only, never document text.
"""
import io, logging, re, shutil, unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import config

log = logging.getLogger("vendorflow.extract")
MIN_CHARS = 40                      # alphanumeric characters needed to call a document "readable"
ALLOWED_KINDS = ("pdf", "png", "jpeg", "txt")

@dataclass
class Extraction:
    status: str
    text: str = ""
    method: str = ""                # text | ocr | text+ocr | plain
    confidence: Optional[float] = None   # mean OCR word confidence 0-100; None when no OCR was needed
    pages: int = 0
    message: str = ""
    @property
    def ok(self): return self.status == "ok"

# ---------- file type (by content, not extension) ----------
def sniff_kind(data: bytes) -> Optional[str]:
    if data[:5] == b"%PDF-": return "pdf"
    if data[:8] == b"\x89PNG\r\n\x1a\n": return "png"
    if data[:3] == b"\xff\xd8\xff": return "jpeg"
    if data and b"\x00" not in data[:4096]:
        try:
            data[:4096].decode("utf-8"); return "txt"
        except UnicodeDecodeError:
            try:
                data[:4096].decode("utf-16"); return "txt" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else None
            except UnicodeDecodeError: return None
    return None

def normalize_text(t: str) -> str:
    """Tidy whitespace/control characters but keep every letter, digit and punctuation mark in identifiers."""
    t = unicodedata.normalize("NFKC", t).replace("\r", "\n").replace("\u00a0", " ")
    t = "".join(c for c in t if c == "\n" or c == "\t" or unicodedata.category(c)[0] != "C")
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r" ?\n ?", "\n", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()

def _alnum(t: str) -> int: return sum(c.isalnum() for c in t)

# ---------- Tesseract ----------
_probe_cache = {}
def tesseract_status():
    """(available, message). Honors TESSERACT_CMD, else looks on PATH."""
    cmd = config.TESSERACT_CMD or shutil.which("tesseract") or ""
    if cmd in _probe_cache: return _probe_cache[cmd]
    try:
        import pytesseract
    except ImportError:
        return False, "The pytesseract package is not installed."
    if not cmd or not (Path(cmd).exists() or shutil.which(cmd)):
        res = (False, "Tesseract executable not found. Install it (e.g. apt install tesseract-ocr) or set TESSERACT_CMD to its full path.")
    else:
        pytesseract.pytesseract.tesseract_cmd = cmd
        try:
            ver = pytesseract.get_tesseract_version()
            langs = pytesseract.get_languages(config="")
            res = (True, f"Tesseract {ver} ready") if "eng" in langs else (False, "Tesseract is installed but the English language data (eng.traineddata) is missing.")
        except (pytesseract.TesseractNotFoundError, pytesseract.TesseractError, OSError) as e:
            res = (False, f"Tesseract could not be started: {type(e).__name__}")
    _probe_cache[cmd] = res
    return res

# ---------- OCR on a PIL image ----------
def _prep(img, binary: bool):
    from PIL import Image, ImageOps
    img = ImageOps.exif_transpose(img).convert("L")
    w, h = img.size
    if w < 1800:                                   # upscale low-resolution scans (max 3x)
        s = min(3.0, 2000 / max(w, 1)); img = img.resize((int(w * s), int(h * s)), Image.LANCZOS)
    img = ImageOps.autocontrast(img, cutoff=1)
    if binary:
        hist = img.histogram(); total = sum(hist); sum_all = sum(i * v for i, v in enumerate(hist))
        wb = sb = 0; best, thr = 0.0, 128                     # Otsu threshold
        for i in range(256):
            wb += hist[i]
            if not wb: continue
            wf = total - wb
            if not wf: break
            sb += i * hist[i]
            mb, mf = sb / wb, (sum_all - sb) / wf
            var = wb * wf * (mb - mf) ** 2
            if var > best: best, thr = var, i
        img = img.point(lambda p: 255 if p > thr else 0)
    return img

def _ocr_once(img, psm: int):
    import pytesseract
    d = pytesseract.image_to_data(img, lang="eng", config=f"--psm {psm}", output_type=pytesseract.Output.DICT, timeout=config.OCR_TIMEOUT_S)
    lines, confs = {}, []
    for i, word in enumerate(d["text"]):
        word = word.strip()
        if not word: continue
        lines.setdefault((d["block_num"][i], d["par_num"][i], d["line_num"][i]), []).append(word)
        try:
            c = float(d["conf"][i])
            if c >= 0: confs.append(c)
        except (TypeError, ValueError): pass
    text = "\n".join(" ".join(w) for w in lines.values())
    return text, (sum(confs) / len(confs) if confs else 0.0)

def ocr_image(img):
    """Returns (text, confidence). Tries grayscale, then binarised; if poor, tries 90/180/270 degree rotations."""
    def score(r): return _alnum(r[0]) * max(r[1], 1)
    gray, binary = _prep(img, False), _prep(img, True)
    best = _ocr_once(gray, 3)
    if best[1] < 70 or _alnum(best[0]) < MIN_CHARS:
        for cand in (_ocr_once(binary, 6), _ocr_once(gray, 6)):
            if score(cand) > score(best): best = cand
    if best[1] < 55 or _alnum(best[0]) < MIN_CHARS:      # maybe rotated
        for deg in (90, 180, 270):
            cand = _ocr_once(gray.rotate(deg, expand=True), 3)
            if score(cand) > score(best): best = cand
    return best

# ---------- PDF backends: PyMuPDF preferred; pypdfium2 used if PyMuPDF is not installed ----------
class _Fitz:
    def __init__(self, path):
        import fitz
        self.doc = fitz.open(path)
        self.encrypted = bool(self.doc.needs_pass)
        self.n = 0 if self.encrypted else len(self.doc)
    def text(self, i): return self.doc[i].get_text()
    def image(self, i, dpi):
        from PIL import Image
        pix = self.doc[i].get_pixmap(dpi=dpi, alpha=False)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

class _Pdfium:
    def __init__(self, path):
        import pypdfium2 as pdfium
        self.encrypted = False
        try: self.doc = pdfium.PdfDocument(str(path))
        except pdfium.PdfiumError as e:
            if "password" in str(e).lower(): self.encrypted, self.n = True, 0; return
            raise
        self.n = len(self.doc)
    def text(self, i): return self.doc[i].get_textpage().get_text_range()
    def image(self, i, dpi): return self.doc[i].render(scale=dpi / 72).to_pil().convert("RGB")

def _open_pdf(path):
    try: import fitz  # noqa: F401
    except ImportError:
        return _Pdfium(path)
    return _Fitz(path)

def _extract_pdf(path) -> Extraction:
    try: pdf = _open_pdf(path)
    except ImportError:
        return Extraction("unsupported", message="No PDF library is installed on the server (install PyMuPDF).")
    except Exception as e:                      # library-specific open errors: file is not a readable PDF
        log.warning("pdf open failed: %s", type(e).__name__)
        return Extraction("corrupt", message="This PDF is damaged and could not be opened. Please upload a fresh copy.")
    if pdf.encrypted:
        return Extraction("encrypted", message="This PDF is password protected. Please upload an unprotected copy.")
    if pdf.n == 0: return Extraction("corrupt", message="This PDF has no pages.")
    n = min(pdf.n, config.MAX_PDF_PAGES)
    ocr_ok, ocr_msg = tesseract_status()
    parts, confs, used_text, used_ocr, ocr_tried, ocr_errors = [], [], False, False, False, 0
    for i in range(n):
        try: t = normalize_text(pdf.text(i))
        except Exception as e:
            log.warning("pdf text page failed: %s", type(e).__name__); t = ""
        if _alnum(t) >= 20:
            parts.append(t); used_text = True; continue
        if not ocr_ok: continue
        ocr_tried = True
        try:
            o, c = ocr_image(pdf.image(i, 200))
            parts.append(normalize_text(o)); confs.append(c); used_ocr = True
        except Exception as e:
            ocr_errors += 1; log.warning("ocr page failed: %s", type(e).__name__)
    text = "\n\n".join(p for p in parts if p)
    method = "text+ocr" if used_text and used_ocr else "ocr" if used_ocr else "text"
    conf = (sum(confs) / len(confs)) if confs else None
    if _alnum(text) >= MIN_CHARS:
        note = f" Only the first {n} of {pdf.n} pages were read." if pdf.n > n else ""
        return Extraction("ok", text, method, conf, pdf.n, "Text read from the document." + note)
    if not ocr_ok:
        return Extraction("ocr_unavailable", text, "text", None, pdf.n, f"This looks like a scanned document, but text recognition (OCR) is unavailable on the server: {ocr_msg}")
    return Extraction("ocr_failed", text, method, conf, pdf.n, "Text recognition ran but could not read enough text. Please upload a clearer, higher-resolution copy.")

def _extract_image(path) -> Extraction:
    from PIL import Image
    try:
        Image.MAX_IMAGE_PIXELS = 50_000_000
        with Image.open(path) as im:
            im.load(); img = im.copy()
    except (OSError, Image.DecompressionBombError, ValueError) as e:
        log.warning("image open failed: %s", type(e).__name__)
        return Extraction("corrupt", message="This image is damaged or too large to open. Please upload a fresh copy.")
    ok, msg = tesseract_status()
    if not ok:
        return Extraction("ocr_unavailable", pages=1, message=f"Text recognition (OCR) is unavailable on the server: {msg}")
    try: text, conf = ocr_image(img)
    except Exception as e:                       # pytesseract raises several unrelated types (RuntimeError on timeout, etc.)
        log.warning("ocr failed: %s", type(e).__name__)
        return Extraction("ocr_failed", pages=1, method="ocr", message="Text recognition failed on this image. Please upload a clearer copy.")
    text = normalize_text(text)
    if _alnum(text) >= MIN_CHARS:
        return Extraction("ok", text, "ocr", conf, 1, f"Text read by OCR (confidence {conf:.0f}%).")
    return Extraction("ocr_failed", text, "ocr", conf, 1, "Text recognition could not read enough text. Please upload a clearer, higher-resolution copy.")

def extract_document(path) -> Extraction:
    path = Path(path)
    try:
        size = path.stat().st_size
        if size == 0: return Extraction("empty_file", message="The uploaded file is empty.")
        with open(path, "rb") as f: head = f.read(8192)
    except OSError as e:
        log.error("cannot read upload: %s", type(e).__name__)
        return Extraction("corrupt", message="The uploaded file could not be read.")
    kind = sniff_kind(head)
    if kind is None:
        return Extraction("unsupported", message="Unsupported file type. Upload a PDF, JPG, PNG or TXT file.")
    if kind == "txt":
        text = normalize_text(path.read_bytes().decode("utf-8-sig", errors="replace"))
        if _alnum(text) < MIN_CHARS: return Extraction("empty_file", text, "plain", None, 1, "The text file has too little readable content.")
        return Extraction("ok", text, "plain", None, 1, "Text file read.")
    res = _extract_pdf(path) if kind == "pdf" else _extract_image(path)
    log.info("extracted kind=%s status=%s method=%s pages=%s chars=%s", kind, res.status, res.method, res.pages, len(res.text))
    return res
