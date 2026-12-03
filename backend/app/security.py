"""Optional API-key protection.

Set ``API_KEY`` to require an ``X-API-Key`` header (or ``Authorization: Bearer``)
on every request. When it is unset the API stays open, which keeps local
development unchanged.

Browser elements that cannot send headers (``<audio>``, file downloads) use a
short-lived signed URL from ``signed_url`` instead of carrying the key itself.
"""

import hashlib
import hmac
import os
import re
import time
from typing import Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

PUBLIC_PATHS = {"/", "/health", "/docs", "/redoc", "/openapi.json", "/api/auth/login"}
SIGNED_URL_TTL_SECONDS = 300
SIGNABLE_PATH = re.compile(r"/api/(chunks/[^/]+/audio|export/download|export/csv)")
MAX_EXPIRES_DIGITS = 12


def configured_api_key() -> str:
    return os.getenv("API_KEY", "").strip()


def _signature(path: str, expires: int, key: str) -> str:
    return hmac.new(key.encode(), f"{path}:{expires}".encode(), hashlib.sha256).hexdigest()


def signed_url(url: str, key: str, now: Optional[float] = None) -> str:
    """Return ``url`` with an expiry and a signature bound to its path.

    Raises ValueError for any path outside SIGNABLE_PATH (audio and export downloads).
    """
    path = url.split("?", 1)[0]
    if not SIGNABLE_PATH.fullmatch(path):
        raise ValueError("Only audio and export download paths can be signed")
    expires = int(time.time() if now is None else now) + SIGNED_URL_TTL_SECONDS
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}expires={expires}&signature={_signature(path, expires, key)}"


def signature_valid(path: str, expires: Optional[str], signature: Optional[str], key: str,
                    now: Optional[float] = None) -> bool:
    """True when ``signature`` was issued for ``path`` and has not expired."""
    if not SIGNABLE_PATH.fullmatch(path) or not expires or not signature or not (expires.isascii() and expires.isdigit()) or len(expires) > MAX_EXPIRES_DIGITS:
        return False
    if int(expires) < (time.time() if now is None else now):
        return False
    return hmac.compare_digest(signature.encode(), _signature(path, int(expires), key).encode())


class APIKeyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        expected = configured_api_key()
        if not expected or request.method == "OPTIONS" or request.url.path in PUBLIC_PATHS:
            return await call_next(request)

        provided = request.headers.get("X-API-Key")
        if not provided:
            authorization = request.headers.get("Authorization", "")
            if authorization.lower().startswith("bearer "):
                provided = authorization[7:].strip()

        if provided and hmac.compare_digest(provided.encode(), expected.encode()):
            return await call_next(request)

        query = request.query_params
        if request.method == "GET" and signature_valid(
            request.url.path, query.get("expires"), query.get("signature"), expected
        ):
            return await call_next(request)

        return JSONResponse({"detail": "Invalid or missing API key"}, status_code=401)
