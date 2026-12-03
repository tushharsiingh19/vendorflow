import time, unittest
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
import config, tokens

ISS = "https://test.clerk.example"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)

def make(sub="user_1", key=KEY, alg="RS256", **over):
    now = int(time.time())
    claims = {"sub": sub, "iss": ISS, "iat": now, "exp": now + 300, "azp": "http://localhost:5173", **over}
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm=alg)

class AuthTokenTests(unittest.TestCase):
    def setUp(self):
        self.saved = (config.CLERK_ISSUER, config.ADMIN_USER_IDS, config.AUTH_DISABLED, config.CORS_ORIGINS, tokens._get_key)
        config.CLERK_ISSUER, config.ADMIN_USER_IDS, config.AUTH_DISABLED, config.CORS_ORIGINS = ISS, {"admin_1"}, False, ["http://localhost:5173"]
        tokens._get_key = lambda token: KEY.public_key()          # stands in for the Clerk JWKS lookup
    def tearDown(self): config.CLERK_ISSUER, config.ADMIN_USER_IDS, config.AUTH_DISABLED, config.CORS_ORIGINS, tokens._get_key = self.saved

    def test_valid_token(self):
        u = tokens.user_from_token(make()); self.assertEqual((u.id, u.is_admin), ("user_1", False))
    def test_admin_from_allowlist(self): self.assertTrue(tokens.user_from_token(make("admin_1")).is_admin)
    def test_expired(self):
        with self.assertRaises(jwt.ExpiredSignatureError): tokens.user_from_token(make(exp=int(time.time()) - 600))
    def test_wrong_issuer(self):
        with self.assertRaises(jwt.InvalidIssuerError): tokens.user_from_token(make(iss="https://evil.example"))
    def test_signed_with_other_key(self):
        with self.assertRaises(jwt.InvalidSignatureError): tokens.user_from_token(make(key=OTHER))
    def test_missing_subject(self):
        with self.assertRaises(jwt.MissingRequiredClaimError): tokens.user_from_token(make(sub=None))
    def test_unauthorised_party(self):
        with self.assertRaises(jwt.InvalidTokenError): tokens.user_from_token(make(azp="https://evil.example"))
    def test_hs256_key_confusion_rejected(self):
        pub = KEY.public_key().public_bytes(__import__("cryptography.hazmat.primitives.serialization", fromlist=["x"]).Encoding.PEM,
                                            __import__("cryptography.hazmat.primitives.serialization", fromlist=["x"]).PublicFormat.SubjectPublicKeyInfo)
        forged = jwt.encode({"sub": "admin_1", "iss": ISS, "iat": int(time.time()), "exp": int(time.time()) + 300}, "secret", algorithm="HS256")
        with self.assertRaises(jwt.PyJWTError): tokens.user_from_token(forged)
    def test_alg_none_rejected(self):
        forged = jwt.encode({"sub": "admin_1", "iss": ISS, "iat": int(time.time()), "exp": int(time.time()) + 300}, None, algorithm="none")
        with self.assertRaises(jwt.PyJWTError): tokens.user_from_token(forged)
    def test_garbage(self):
        with self.assertRaises(jwt.PyJWTError): tokens.user_from_token("not.a.jwt")
    def test_startup_fails_closed(self):
        config.CLERK_ISSUER = ""
        with self.assertRaises(RuntimeError): tokens.startup_check()
        config.AUTH_DISABLED = True; tokens.startup_check()      # explicit local-dev opt-out is allowed
    def test_auth_disabled_refused_when_hosted(self):
        import os; config.AUTH_DISABLED = True; os.environ["RENDER"] = "true"
        try:
            with self.assertRaises(RuntimeError): tokens.startup_check()
        finally: os.environ.pop("RENDER")

if __name__ == "__main__": unittest.main()
