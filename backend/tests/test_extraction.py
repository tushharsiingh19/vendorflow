import os, tempfile, unittest
from pathlib import Path
import config, extract
from extract import extract_document
from tests.fixtures import *

LINES = inc_text().strip().split("\n")
def need_ocr(): return unittest.skipUnless(extract.tesseract_status()[0], "Tesseract not installed")

class ExtractionTests(unittest.TestCase):
    def setUp(self): self.d = Path(tempfile.mkdtemp())
    def p(self, n): return self.d / n

    def test_text_pdf(self):
        r = extract_document(text_pdf([LINES], self.p("a.pdf")))
        self.assertEqual((r.status, r.method), ("ok", "text")); self.assertIn("CERTIFICATE OF INCORPORATION", r.text)
    def test_multipage_text_pdf(self):
        r = extract_document(text_pdf([LINES, pan_text().split("\n")], self.p("m.pdf")))
        self.assertEqual(r.pages, 2); self.assertIn("ABCDE1234F", r.text); self.assertIn("Registrar of Companies", r.text)
    @need_ocr()
    def test_scanned_pdf(self):
        r = extract_document(scanned_pdf([render_image(LINES, self.p("s.png"))], self.p("s.pdf")))
        self.assertEqual(r.status, "ok"); self.assertEqual(r.method, "ocr"); self.assertIn("U12345KA2020PTC123456", r.text.replace(" ", ""))
    @need_ocr()
    def test_multipage_scanned_pdf(self):
        a = render_image(LINES, self.p("1.png")); b = render_image(pan_text().strip().split("\n"), self.p("2.png"))
        r = extract_document(scanned_pdf([a, b], self.p("ms.pdf")))
        self.assertEqual(r.pages, 2); self.assertIn("ABCDE1234F", r.text)
    @need_ocr()
    def test_png_and_jpg(self):
        for ext in ("png", "jpg"):
            r = extract_document(render_image(pan_text().strip().split("\n"), self.p("i." + ext)))
            self.assertEqual(r.status, "ok", ext); self.assertIn("ABCDE1234F", r.text)
    @need_ocr()
    def test_rotated_and_low_resolution_image(self):
        r = extract_document(render_image(pan_text().strip().split("\n"), self.p("rot.png"), rotate=90))
        self.assertIn("ABCDE1234F", r.text)
        r = extract_document(render_image(pan_text().strip().split("\n"), self.p("low.png"), width=700))
        self.assertEqual(r.status, "ok"); self.assertIn("ABCDE1234F", r.text)
    def test_empty_file(self):
        self.p("e.pdf").write_bytes(b""); self.assertEqual(extract_document(self.p("e.pdf")).status, "empty_file")
    def test_corrupt_pdf(self):
        self.p("c.pdf").write_bytes(b"%PDF-1.4\nthis is not really a pdf at all\n"); self.assertEqual(extract_document(self.p("c.pdf")).status, "corrupt")
    def test_corrupt_image(self):
        self.p("c.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"junk" * 50); self.assertEqual(extract_document(self.p("c.png")).status, "corrupt")
    def test_unsupported_format(self):
        self.p("z.zip").write_bytes(b"PK\x03\x04" + bytes(range(256))); r = extract_document(self.p("z.zip"))
        self.assertEqual(r.status, "unsupported"); self.assertFalse(r.ok)
    def test_encrypted_pdf(self):
        r = extract_document(text_pdf([LINES], self.p("enc.pdf"), encrypt="secret")); self.assertEqual(r.status, "encrypted")
    def test_content_not_extension(self):       # a PDF named .png is still read as a PDF
        src = text_pdf([LINES], self.p("real.pdf")); fake = self.p("fake.png"); fake.write_bytes(src.read_bytes())
        self.assertEqual(extract_document(fake).status, "ok")
    def test_txt(self):
        self.p("t.txt").write_text(inc_text()); r = extract_document(self.p("t.txt")); self.assertEqual((r.status, r.method), ("ok", "plain"))
    def test_tesseract_unavailable(self):
        old = config.TESSERACT_CMD; config.TESSERACT_CMD = str(self.d / "no-such-tesseract"); extract._probe_cache.clear()
        try:
            ok, msg = extract.tesseract_status(); self.assertFalse(ok); self.assertIn("TESSERACT_CMD", msg)
            img = render_image(LINES, self.p("x.png")); r = extract_document(img)
            self.assertEqual(r.status, "ocr_unavailable"); self.assertIn("unavailable", r.message)
            self.assertEqual(extract_document(text_pdf([LINES], self.p("t.pdf"))).status, "ok")   # text PDFs need no OCR
        finally: config.TESSERACT_CMD = old; extract._probe_cache.clear()
    @need_ocr()
    def test_blank_scan_is_ocr_failed_not_invalid(self):
        from PIL import Image
        Image.new("RGB", (1200, 800), "white").save(self.p("blank.png")); r = extract_document(self.p("blank.png"))
        self.assertEqual(r.status, "ocr_failed")
    def test_normalize_keeps_identifiers(self):
        self.assertEqual(extract.normalize_text("PAN:\u00a0ABCDE1234F \r\n\r\n\r\n\r\nGSTIN\t29ABCDE1234F1Z5"), "PAN: ABCDE1234F\n\nGSTIN 29ABCDE1234F1Z5")

if __name__ == "__main__": unittest.main()
