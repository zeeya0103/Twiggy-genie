"""Password hashing (scrypt) and opaque bearer tokens (only their hash is stored)."""
import hashlib
import hmac
import secrets

from . import config
from .db import AuthToken, Session, User, now


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split("$")
    except ValueError:
        return False
    check = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return hmac.compare_digest(check.hex(), digest)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(user_id: int) -> str:
    token = "tg_" + secrets.token_urlsafe(32)
    with Session() as s:
        s.add(AuthToken(token_hash=_digest(token), user_id=user_id, expires_at=now() + config.TOKEN_TTL))
        s.commit()
    return token


def user_for_token(token: str) -> User | None:
    if not token:
        return None
    with Session() as s:
        row = s.get(AuthToken, _digest(token))
        if not row or row.expires_at < now():
            return None
        return s.get(User, row.user_id)


def revoke_token(token: str) -> None:
    with Session() as s:
        row = s.get(AuthToken, _digest(token))
        if row:
            s.delete(row)
            s.commit()
