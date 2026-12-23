"""Local accounts and roles, stored in the database.

Auth is off by default for a single-user laptop. Setting EDITORIAL_AUTH=required
turns on bearer-token auth for every API route except health.

Tokens are shown once when created; only their SHA-256 hash is stored.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timezone
from typing import Literal

from .models import User
from .storage import Store

Role = Literal["viewer", "editor", "admin"]
ROLE_RANK = {"viewer": 0, "editor": 1, "admin": 2}


def _store(store: Store | None = None) -> Store:
    from .config import database_dsn

    return store or Store(database_dsn())


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def list_users(store: Store | None = None) -> list[User]:
    return _store(store).list_users()


def create_user(email: str, role: Role = "editor", store: Store | None = None) -> tuple[User, str]:
    email = email.strip().lower()
    if not email or "@" not in email:
        raise ValueError("a valid email is required")
    if role not in ROLE_RANK:
        raise ValueError("role must be viewer, editor, or admin")

    st = _store(store)
    if st.get_user_by_email(email) is not None:
        raise ValueError(f"{email} already exists")

    token = "edt_" + secrets.token_urlsafe(32)
    user = User(
        id="usr_" + secrets.token_hex(6),
        email=email,
        role=role,
        token_hash=_hash(token),
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    st.save_user(user)
    return user, token


def delete_user(email: str, store: Store | None = None) -> bool:
    return _store(store).delete_user(email.strip().lower())


def authenticate(token: str, store: Store | None = None) -> User | None:
    if not token:
        return None
    candidate = _hash(token)
    for user in _store(store).list_users():
        if hmac.compare_digest(user.token_hash, candidate):
            return user
    return None


def enabled() -> bool:
    return os.environ.get("EDITORIAL_AUTH", "").lower() == "required"
