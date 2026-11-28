from datetime import datetime, timedelta, timezone
from uuid import UUID

import bcrypt
import jwt


def hash_password(password: str) -> str:
    password_bytes = password.encode("utf-8")
    if len(password_bytes) > 72:
        raise ValueError("Passwords cannot exceed 72 UTF-8 bytes")
    return bcrypt.hashpw(password_bytes, bcrypt.gensalt(rounds=12)).decode("ascii")


def verify_password(password: str, password_hash: str | None) -> bool:
    if not password_hash:
        return False
    try:
        password_bytes = password.encode("utf-8")
        if len(password_bytes) > 72:
            return False
        return bcrypt.checkpw(password_bytes, password_hash.encode("ascii"))
    except (ValueError, TypeError, UnicodeError):
        return False


def create_access_token(
    user_id: UUID,
    email: str,
    role: str | None,
    secret_key: str,
    *,
    expires_in_minutes: int,
) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": str(user_id),
        "email": email,
        "role": role,
        "iat": now,
        "exp": now + timedelta(minutes=expires_in_minutes),
        "iss": "hackeps-api",
        "aud": "hackeps-api",
    }
    return jwt.encode(claims, secret_key, algorithm="HS256")