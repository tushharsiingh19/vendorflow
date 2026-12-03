import unittest
from validation import validate, decide, classify, sim
from tests.fixtures import *

def run(form=None, docs=None):
    r = validate({**FORM, **(form or {})}, docs if docs is not None else good_docs())
    return decide(r)[0], r
def failing(r): return [x["check"] for x in r if x["status"] != "pass"]

class ValidationTests(unittest.TestCase):
    def test_01_approved(self):
        s, r = run(); self.assertEqual(s, "Approved", failing(r))
    def test_02_missing_document_pending(self):
        d = good_docs(); del d["gst"]; s, r = run(docs=d)
        self.assertEqual(s, "Pending"); self.assertIn("Document: GST Certificate", failing(r))
    def test_03_gstin_pan_mismatch_pending(self):
        s, r = run(form={"gstin": "29ZZZZZ9999Z1Z5"}); self.assertEqual(s, "Pending"); self.assertIn("GSTIN vs PAN", failing(r))
    def test_04a_corroborated_identity_mismatch_rejected(self):
        d = good_docs(incorporation=doc(inc_text("Zenith Traders Private Limited")), gst=doc(gst_text(name="ZENITH TRADERS PVT LTD")))
        s, r = run(docs=d); self.assertEqual(s, "Rejected")
    def test_04b_single_document_mismatch_only_pending(self):
        s, r = run(docs=good_docs(incorporation=doc(inc_text("Zenith Traders Private Limited")))); self.assertEqual(s, "Pending")
    def test_04c_documents_disagree_with_each_other_pending(self):
        d = good_docs(incorporation=doc(inc_text("Zenith Traders Private Limited")), gst=doc(gst_text(name="QUANTUM FOODS LTD")))
        self.assertEqual(run(docs=d)[0], "Pending")
    def test_05_invalid_pan(self):
        s, r = run(form={"pan": "ABC12"}); self.assertIn("PAN format", failing(r)); self.assertEqual(s, "Pending")
    def test_06_invalid_gstin(self):
        s, r = run(form={"gstin": "29ABC"}); self.assertIn("GSTIN format", failing(r))
    def test_07_invalid_ifsc(self):
        s, r = run(form={"ifsc": "HDFC1234567"}); self.assertIn("IFSC format", failing(r))
    def test_08_missing_state(self):
        s, r = run(form={"registered_state": ""}); self.assertEqual(s, "Pending"); self.assertIn("Completeness", failing(r))
    def test_08b_gstin_state_mismatch(self):
        s, r = run(form={"registered_state": "Maharashtra"}); self.assertIn("GSTIN state code", failing(r)); self.assertEqual(s, "Pending")
    def test_09a_ocr_failure_is_pending_not_rejected(self):
        d = good_docs(incorporation=doc("", "ocr_failed", None, "could not read"), bank=doc("", "ocr_unavailable"))
        s, r = run(docs=d); self.assertEqual(s, "Pending"); self.assertNotIn("critical", [x["status"] for x in r])
    def test_09b_low_confidence_name_mismatch_never_rejects(self):
        d = good_docs(incorporation=doc(inc_text("Zenith Traders Private Limited"), confidence=40), gst=doc(gst_text(name="ZENITH TRADERS PVT LTD"), confidence=40))
        self.assertEqual(run(docs=d)[0], "Pending")
    def test_09c_unrecognisable_text_needs_review(self):
        d = good_docs(pan=doc("lorem ipsum dolor sit amet consectetur adipiscing elit sed do"))
        s, r = run(docs=d); self.assertEqual(s, "Pending")
    def test_10_suffix_variations_match(self):
        for name in ("ABC Pvt Ltd", "ABC PVT. LTD.", "ABC Private Limited", "M/s ABC Private Limited"):
            s, r = run(form={"company_name": name}); self.assertEqual(s, "Approved", (name, failing(r)))
        self.assertGreater(sim("ABC Pvt Ltd", "ABC Private Limited"), 0.99)
    def test_wrong_document_type_detected(self):
        s, r = run(docs=good_docs(bank=doc(pan_text()))); self.assertEqual(s, "Pending"); self.assertIn("Document: Cancelled Cheque / Bank Proof", failing(r))
    def test_bank_holder_mismatch_pending(self):
        s, r = run(docs=good_docs(bank=doc(bank_text(holder="XYZ Traders")))); self.assertEqual(s, "Pending")
    def test_proprietor_personal_pan_name_not_compared(self):
        s, r = run(form={"pan": "ABCPE1234F", "gstin": "29ABCPE1234F1Z5"},
                   docs=good_docs(pan=doc(pan_text("ABCPE1234F", "RAMESH KUMAR")), gst=doc(gst_text("29ABCPE1234F1Z5"))))
        self.assertEqual(s, "Approved", failing(r))
    def test_gstin_on_certificate_differs(self):
        s, r = run(docs=good_docs(gst=doc(gst_text("29QWERT5678K1Z3")))); self.assertIn("GSTIN vs GST Certificate", failing(r))
    def test_ocr_spaced_identifiers_still_match(self):
        s, r = run(docs=good_docs(pan=doc(pan_text("ABCDE 1234 F")))); self.assertEqual(s, "Approved", failing(r))
    def test_classifier(self):
        self.assertEqual(classify(inc_text())[:2], ("incorporation", "confident"))
        self.assertEqual(classify("random words only")[1], "unknown")

if __name__ == "__main__": unittest.main()
