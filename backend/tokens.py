"""Clerk session-token verification (framework-independent). The backend never sees passwords; it checks Clerk's RS256-signed JWT."""
import logging, os
from dataclasses import dataclass

import jwt

import config

log = logging.getLogger("vendorflow.auth")
_client = None

@dataclass(frozen=True)
class User:
    id: str
    is_admin: bool = False

def startup_check():
    """Fail closed: the app refuses to start without auth configured, unless explicitly disabled for local development."""
    if config.AUTH_DISABLED:
        if os.getenv("RENDER") or os.getenv("VERCEL"):
            raise RuntimeError("AUTH_DISABLED must not be set in a hosted environment.")
        log.warning("AUTH_DISABLED is on: every request is treated as an admin user. Local development only.")
    elif not config.CLERK_ISSUER:
        raise RuntimeError("CLERK_ISSUER is not set. Configure Clerk (see README) or set AUTH_DISABLED=true for local development.")

def _get_key(token: str):
    global _client
    url = config.CLERK_JWKS_URL or config.CLERK_ISSUER + "/.well-known/jwks.json"
    if _client is None or _client.uri != url:
        _client = jwt.PyJWKClient(url, cache_keys=True, lifespan=3600)
    return _client.get_signing_key_from_jwt(token).key

def verify_token(token: str) -> dict:
    key = _get_key(token)
    claims = jwt.decode(token, key, algorithms=["RS256"], issuer=config.CLERK_ISSUER, leeway=10,
                        options={"require": ["exp", "iat", "iss", "sub"], "verify_aud": False})
    azp = claims.get("azp")                      # authorised party: the frontend origin that requested the token
    if azp and config.CORS_ORIGINS and azp.rstrip("/") not in config.CORS_ORIGINS:
        raise jwt.InvalidTokenError("unauthorised party")
    return claims

def user_from_token(token: str) -> User:
    """Raises jwt.PyJWTError if the token is not valid."""
    claims = verify_token(token)
    return User(claims["sub"], claims["sub"] in config.ADMIN_USER_IDS)
