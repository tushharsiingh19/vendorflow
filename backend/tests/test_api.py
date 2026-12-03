"""End-to-end API tests (FastAPI TestClient). Skipped automatically when fastapi/sqlalchemy/httpx are not installed."""
import importlib.util, os, tempfile, unittest
HAVE = all(importlib.util.find_spec(m) for m in ("fastapi", "sqlalchemy", "httpx", "multipart"))
from tests.fixtures import *
from tests.test_auth import make, KEY, ISS

@unittest.skipUnless(HAVE, "fastapi/sqlalchemy/httpx not installed")
class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(); os.environ["DATA_DIR"] = cls.tmp
        os.environ.pop("DATABASE_URL", None); os.environ.pop("UPLOAD_DIR", None)
        from fastapi.testclient import TestClient
        import config, tokens
        config.CLERK_ISSUER, config.ADMIN_USER_IDS, config.AUTH_DISABLED, config.CORS_ORIGINS = ISS, {"admin_1"}, False, ["http://localhost:5173"]
        tokens._get_key = lambda token: KEY.public_key()          # real JWT verification, local key instead of Clerk's JWKS
        import main
        cls.config, cls.main = config, main
        cls.client = TestClient(main.app); cls.client.__enter__()      # runs startup (table creation)
    @classmethod
    def tearDownClass(cls): cls.client.__exit__(None, None, None)

    def setUp(self): self.u = "user_" + os.urandom(3).hex()      # a fresh vendor per test so versions start at 1
    def hdr(self, user): return {"Authorization": "Bearer " + make(user or self.u)}
    def get(self, url, user=None, **kw): return self.client.get(url, headers=self.hdr(user), **kw)
    def post(self, url, user=None, **kw): return self.client.post(url, headers=self.hdr(user), **kw)

    def files(self, **over):
        d = {"incorporation": inc_text(), "pan_doc": pan_text(), "gst": gst_text(), "bank": bank_text(), **over}
        return {k: (f"{k}.txt", v.encode() if isinstance(v, str) else v, "text/plain") for k, v in d.items() if v is not None}
    def submit(self, form=None, files=None, email=None, user=None):
        f = {**FORM, **(form or {})}; f["contact_email"] = email or f"v{os.urandom(3).hex()}@abc.example"
        return self.post("/submissions", user=user, data=f, files=files if files is not None else self.files())

    def test_health(self):
        r = self.client.get("/health"); self.assertEqual(r.status_code, 200); self.assertEqual(r.json()["database"], "ok")
    def test_create_get_results_list(self):
        r = self.submit(); self.assertEqual(r.status_code, 200, r.text); s = r.json()
        self.assertEqual((s["status"], s["version"]), ("Approved", 1))
        self.assertEqual(self.get(f"/submissions/{s['id']}").json()["id"], s["id"])
        res = self.get(f"/submissions/{s['id']}/results").json(); self.assertTrue(all(x["status"] == "pass" for x in res))
        self.assertIn(s["id"], [x["id"] for x in self.get("/submissions").json()])
        self.assertEqual(self.get("/submissions/999999").status_code, 404)
    def test_sensitive_values_masked(self):
        s = self.submit().json(); body = self.get(f"/submissions/{s['id']}").text
        for raw in ("ABCDE1234F", "29ABCDE1234F1Z5", "123456789012"): self.assertNotIn(raw, body)
    def test_resubmit_versions_and_document_retention(self):
        email = f"rs{os.urandom(3).hex()}@abc.example"
        first = self.submit(form={"gstin": "29ZZZZZ9999Z1Z5"}, email=email).json()
        self.assertEqual(first["status"], "Pending")
        r = self.post(f"/submissions/{first['id']}/resubmit", data={**FORM},   # corrected GSTIN restored; upload only a new PAN card
                             files=self.files(incorporation=None, gst=None, bank=None, pan_doc=pan_text()))
        self.assertEqual(r.status_code, 200, r.text); second = r.json()
        self.assertEqual((second["version"], second["status"]), (2, "Approved"))         # GST/incorporation/bank carried over
        self.assertEqual({d["type"] for d in second["documents"]}, {"incorporation", "pan", "gst", "bank"})
        self.assertEqual([h["version"] for h in second["history"]], [1, 2])
        self.assertEqual(self.get(f"/submissions/{first['id']}").json()["status"], "Pending")  # history preserved
    def test_resubmit_keeps_masked_values_and_replaces_document(self):
        email = f"mk{os.urandom(3).hex()}@abc.example"; first = self.submit(email=email).json()
        m = self.get(f"/submissions/{first['id']}").json()["form"]
        r = self.post(f"/submissions/{first['id']}/resubmit", data={**m}, files=self.files(incorporation=None, pan_doc=None, gst=None, bank=bank_text(holder="XYZ Traders")))
        self.assertEqual(r.status_code, 200, r.text); self.assertEqual(r.json()["status"], "Pending")   # masked PAN/GSTIN/account kept from v1; bank replaced
    def test_invalid_uploads(self):
        self.assertEqual(self.submit(files={"gst": ("g.zip", b"PK\x03\x04" + bytes(range(200)), "application/zip")}).status_code, 415)
        self.assertEqual(self.submit(files={"gst": ("g.txt", b"", "text/plain")}).status_code, 400)
        old = self.config.MAX_UPLOAD_MB; self.config.MAX_UPLOAD_MB = 1
        try: self.assertEqual(self.submit(files={"gst": ("g.txt", b"a" * (2 * 1024 * 1024), "text/plain")}).status_code, 413)
        finally: self.config.MAX_UPLOAD_MB = old
        self.assertEqual(self.post("/submissions", data={"company_name": "", "contact_email": ""}).status_code, 422)
    def test_unsafe_filename_is_neutralised(self):
        f = {"gst": ("../../../etc/evil.txt", gst_text().encode(), "text/plain")}
        s = self.submit(files=f).json(); name = [d["filename"] for d in s["documents"]][0]
        self.assertNotIn("/", name); self.assertNotIn("..", name.replace("evil", ""))
        stored = list(self.config.UPLOAD_DIR.iterdir()); self.assertTrue(all(p.parent == self.config.UPLOAD_DIR for p in stored))
    def test_email_failure_does_not_break_submission(self):
        old = (self.config.SMTP_HOST, self.config.SMTP_PORT); self.config.SMTP_HOST, self.config.SMTP_PORT = "127.0.0.1", 1
        try: self.assertEqual(self.submit().status_code, 200)
        finally: self.config.SMTP_HOST, self.config.SMTP_PORT = old
    def test_authentication_required(self):
        for call in (lambda: self.client.get("/submissions"), lambda: self.client.get("/submissions/1"), lambda: self.client.post("/submissions", data=FORM),
                     lambda: self.client.get("/me"), lambda: self.client.get("/submissions", headers={"Authorization": "Bearer garbage"})):
            self.assertEqual(call().status_code, 401)
        expired = make(exp=1); self.assertEqual(self.client.get("/me", headers={"Authorization": "Bearer " + expired}).status_code, 401)
        self.assertEqual(self.client.get("/health").status_code, 200)         # health stays public
    def test_users_cannot_see_each_others_submissions(self):
        s = self.submit().json(); other = "user_other_" + os.urandom(2).hex()
        for url in (f"/submissions/{s['id']}", f"/submissions/{s['id']}/results"): self.assertEqual(self.get(url, user=other).status_code, 404)
        self.assertEqual(self.post(f"/submissions/{s['id']}/resubmit", user=other, data=FORM, files=self.files()).status_code, 404)
        self.assertNotIn(s["id"], [x["id"] for x in self.get("/submissions", user=other).json()])
        self.assertIn(s["id"], [x["id"] for x in self.get("/submissions").json()])
    def test_admin_reviews_all_but_cannot_resubmit(self):
        s = self.submit().json()
        r = self.get(f"/submissions/{s['id']}", user="admin_1"); self.assertEqual(r.status_code, 200); self.assertFalse(r.json()["can_resubmit"])
        self.assertTrue(self.get(f"/submissions/{s['id']}").json()["can_resubmit"])
        self.assertIn(s["id"], [x["id"] for x in self.get("/submissions", user="admin_1").json()])
        self.assertEqual(self.post(f"/submissions/{s['id']}/resubmit", user="admin_1", data=FORM, files=self.files()).status_code, 404)
        self.assertEqual(self.get("/me", user="admin_1").json()["is_admin"], True)
    def test_cors_only_for_configured_origin(self):
        ok = self.client.get("/health", headers={"Origin": "http://localhost:5173"}); self.assertEqual(ok.headers.get("access-control-allow-origin"), "http://localhost:5173")
        self.assertIsNone(self.client.get("/health", headers={"Origin": "https://evil.example"}).headers.get("access-control-allow-origin"))

if __name__ == "__main__": unittest.main()
