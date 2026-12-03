"""FastAPI dependency: turns the Authorization header into a User (401 otherwise)."""
import logging

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

import config
from tokens import User, startup_check, user_from_token  # noqa: F401  (startup_check re-exported for main.py)

log = logging.getLogger("vendorflow.auth")
bearer = HTTPBearer(auto_error=False)

def current_user(creds: HTTPAuthorizationCredentials = Depends(bearer)) -> User:
    if config.AUTH_DISABLED: return User("dev-user", True)
    if creds is None:
        raise HTTPException(401, "Please sign in.", headers={"WWW-Authenticate": "Bearer"})
    try: return user_from_token(creds.credentials)
    except jwt.PyJWTError as e:
        log.info("token rejected: %s", type(e).__name__)
        raise HTTPException(401, "Your session is invalid or has expired. Please sign in again.", headers={"WWW-Authenticate": "Bearer"})
