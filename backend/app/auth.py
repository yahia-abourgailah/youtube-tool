"""Password hashing, Redis-backed sessions and role checks.

A session is an opaque random token in an HttpOnly cookie. Redis stores only
its SHA-256 hash, mapped to the user id, so a Redis dump cannot be replayed.
A session lasts SESSION_TTL_HOURS from sign-in and is never extended.
The user row is re-read on every request: deactivating a user or changing
their role takes effect immediately.

Use ``Depends(require_role(Role.OPERATOR))`` on a route to protect it.
"""

import hashlib
import os
import secrets
from datetime import datetime, timezone
from typing import Callable, Optional

import redis
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from . import database, models
from .roles import ROLE_RANK, Role

SESSION_COOKIE = "session"
SESSION_TTL_SECONDS = int(os.getenv("SESSION_TTL_HOURS", "12")) * 3600
SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true"
MAX_LOGIN_FAILURES = 5
LOGIN_LOCKOUT_SECONDS = 15 * 60
READ_METHODS = frozenset({"GET", "HEAD"})

_redis = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def _session_key(token: str) -> str:
    return f"session:{hashlib.sha256(token.encode()).hexdigest()}"


def _user_sessions_key(user_id: int) -> str:
    return f"user_sessions:{user_id}"


def _failures_key(email: str) -> str:
    return f"login_failures:{email}"


def authenticate(db: Session, email: str, password: str) -> models.User:
    """Return the active user for these credentials, or raise 401 (429 after repeated failures)."""
    attempts_key = _failures_key(email)
    with _redis.pipeline(transaction=True) as pipe:
        attempts, _ = pipe.incr(attempts_key).expire(attempts_key, LOGIN_LOCKOUT_SECONDS, nx=True).execute()
    if attempts > MAX_LOGIN_FAILURES:
        raise HTTPException(status_code=429, detail="Too many failed logins; try again later")

    user = db.query(models.User).filter(models.User.email == email).first()
    password_ok = verify_password(user.password_hash if user else _DUMMY_HASH, password)
    if not (user and password_ok and user.is_active):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    _redis.delete(_failures_key(email))
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    return user


def start_session(response: Response, user_id: int) -> None:
    token = secrets.token_urlsafe(32)
    key = _session_key(token)
    _redis.set(key, user_id, ex=SESSION_TTL_SECONDS)
    _redis.sadd(_user_sessions_key(user_id), key)
    _redis.expire(_user_sessions_key(user_id), SESSION_TTL_SECONDS)
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_TTL_SECONDS, httponly=True,
        secure=SESSION_COOKIE_SECURE, samesite="strict", path="/",
    )


def end_session(request: Request, response: Response) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        key = _session_key(token)
        user_id = _redis.get(key)
        _redis.delete(key)
        if user_id is not None:
            _redis.srem(_user_sessions_key(int(user_id)), key)
    response.delete_cookie(SESSION_COOKIE, path="/")


def revoke_sessions(user_id: int) -> None:
    """End every session of a user (password change, deactivation)."""
    keys = _redis.smembers(_user_sessions_key(user_id))
    _redis.delete(_user_sessions_key(user_id), *keys)


def current_user(request: Request, db: Session = Depends(database.get_db)) -> models.User:
    """The logged-in, active user; 401 otherwise.

    Also stores ``(id, email)`` on ``request.state.audit_user`` as plain values, which
    stay readable after the route's session is rolled back or closed.
    """
    token = request.cookies.get(SESSION_COOKIE)
    user_id = _redis.get(_session_key(token)) if token else None
    user = db.get(models.User, int(user_id)) if user_id is not None else None
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Not logged in")
    request.state.audit_user = (user.id, user.email)
    return user


def has_role(user: models.User, minimum: Role) -> bool:
    """False for a role string this version does not know, never an error."""
    try:
        return ROLE_RANK[Role(user.role)] >= ROLE_RANK[minimum]
    except ValueError:
        return False


def require_role(minimum: Role) -> Callable[..., models.User]:
    """Dependency factory: the current user if their role is at least ``minimum``, else 403."""
    def dependency(user: models.User = Depends(current_user)) -> models.User:
        if not has_role(user, minimum):
            raise HTTPException(status_code=403, detail=f"Requires the {minimum.value} role")
        return user
    return dependency


def require_access(request: Request, user: models.User = Depends(current_user)) -> models.User:
    """Default guard for every API router: viewers may read, any other method needs operator."""
    minimum = Role.VIEWER if request.method in READ_METHODS else Role.OPERATOR
    if not has_role(user, minimum):
        raise HTTPException(status_code=403, detail=f"Requires the {minimum.value} role")
    return user


def lock_active_admins(db: Session) -> list[int]:
    """Ids of active admins, row-locked until commit so concurrent demotions cannot both pass the last-admin check."""
    query = db.query(models.User.id).filter(models.User.role == Role.ADMIN.value, models.User.is_active.is_(True))
    return [row.id for row in query.with_for_update().all()]
