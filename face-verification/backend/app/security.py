import hashlib
import hmac
import os
import time

import jwt
import numpy as np
from cryptography.fernet import Fernet
from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import User

_fernet = Fernet(settings.template_key.encode())
_bearer = HTTPBearer()


# ---------- passwords (scrypt, stdlib only) ----------
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split("$")
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return hmac.compare_digest(digest.hex(), digest_hex)


# Verified against when the email is unknown, so "no such user" takes as long as "wrong password".
DUMMY_HASH = hash_password("not-a-real-password")


# ---------- signed tokens (sessions + challenges) ----------
def make_token(sub: int, purpose: str, ttl: int, **extra) -> str:
    now = int(time.time())
    payload = {"sub": str(sub), "purpose": purpose, "iat": now, "exp": now + ttl, **extra}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def read_token(token: str, purpose: str) -> dict:
    try:
        data = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401, "invalid_or_expired_token")
    if data.get("purpose") != purpose:
        raise HTTPException(401, "wrong_token_type")
    return data


def current_user(
    creds: HTTPAuthorizationCredentials = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    data = read_token(creds.credentials, "session")
    user = db.get(User, int(data["sub"]))
    if not user:
        raise HTTPException(401, "unknown_user")
    return user


# ---------- face template encryption ----------
def encrypt_template(vec: np.ndarray) -> bytes:
    return _fernet.encrypt(vec.astype(np.float32).tobytes())


def decrypt_template(blob: bytes) -> np.ndarray:
    return np.frombuffer(_fernet.decrypt(blob), dtype=np.float32)


def verified_user(user: User = Depends(current_user), x_face_token: str = Header(...)) -> User:
    """Only users who passed the face check recently (token from /face/verify)."""
    require_face_token(user, x_face_token)
    return user


def require_face_token(user: User, token: str | None) -> None:
    if not token:
        raise HTTPException(403, "face_verification_required")
    data = read_token(token, "face_verified")
    if data["sub"] != str(user.id):
        raise HTTPException(401, "face_token_mismatch")
