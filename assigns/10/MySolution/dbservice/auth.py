"""Password, session, rate-limit, and CSRF authentication layer."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher, exceptions as argon2_exceptions

from .errors import ApiError
from .store import SQLiteStore

USERNAME_RE = __import__("re").compile(r"[A-Za-z0-9][A-Za-z0-9_-]{2,31}\Z")
BLOCKLIST = {"password", "password123", "123456789012345", "correct-horse-battery-staple", "letmein123456789"}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime) -> str:
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def normalize_username(username: str) -> str:
    if not isinstance(username, str):
        raise ApiError(400, "invalid_request", "Username must be a string.")
    normalized = username.strip()
    if not USERNAME_RE.fullmatch(normalized):
        raise ApiError(400, "invalid_username", "Use 3-32 ASCII letters, digits, underscores, or hyphens, starting with a letter or digit.")
    return normalized


def normalize_password(password: str) -> str:
    if not isinstance(password, str):
        raise ApiError(400, "invalid_request", "Password must be a string.")
    normalized = unicodedata.normalize("NFC", password)
    if len(normalized) < 15:
        raise ApiError(400, "password_too_short", "Password must contain at least 15 Unicode code points.")
    if len(normalized) > 256:
        raise ApiError(400, "password_too_long", "Password must contain no more than 256 Unicode code points.")
    if normalized.strip().casefold() in BLOCKLIST:
        raise ApiError(400, "password_blocklisted", "Choose a less common password.")
    return normalized


class AttemptThrottle:
    def __init__(self) -> None:
        self._failures: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def retry_after(self, key: str) -> int:
        with self._lock:
            failures, until = self._failures.get(key, (0, 0.0))
            if until > time.monotonic():
                return max(1, int(until - time.monotonic()))
        return 0

    def blocked(self, account_key: str, client_key: str) -> int:
        return max(self.retry_after(account_key), self.retry_after(client_key))

    def failure(self, key: str) -> None:
        with self._lock:
            failures, _ = self._failures.get(key, (0, 0.0))
            failures += 1
            delay = min(60, 2 ** min(failures - 1, 5))
            self._failures[key] = (failures, time.monotonic() + delay)

    def success(self, *keys: str) -> None:
        with self._lock:
            for key in keys:
                self._failures.pop(key, None)


class AuthLayer:
    def __init__(self, store: SQLiteStore, secret: str, idle_minutes: int = 30, absolute_hours: int = 12) -> None:
        self.store = store
        self.secret = secret.encode("utf-8")
        self.idle_seconds = idle_minutes * 60
        self.absolute_seconds = absolute_hours * 3600
        self.hasher = PasswordHasher(memory_cost=19456, time_cost=2, parallelism=1)
        self.throttle = AttemptThrottle()

    def hash_password(self, password: str) -> str:
        return self.hasher.hash(normalize_password(password))

    def verify_password(self, password: str, verifier: str) -> bool:
        try:
            return self.hasher.verify(verifier, unicodedata.normalize("NFC", password))
        except (argon2_exceptions.VerifyMismatchError, argon2_exceptions.InvalidHashError, ValueError, TypeError):
            return False

    def needs_rehash(self, verifier: str) -> bool:
        try:
            return self.hasher.check_needs_rehash(verifier)
        except (argon2_exceptions.InvalidHashError, ValueError, TypeError):
            return True

    def verifier_hash(self, value: str) -> str:
        return hashlib.sha256(value.encode("ascii")).hexdigest()

    def csrf_token(self, context: str) -> str:
        signature = hmac.new(self.secret, context.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{context}.{signature}"

    def valid_csrf_token(self, token: str, context: str) -> bool:
        if not isinstance(token, str) or "." not in token:
            return False
        nonce, signature = token.rsplit(".", 1)
        expected = hmac.new(self.secret, context.encode("ascii"), hashlib.sha256).hexdigest()
        return nonce == context and hmac.compare_digest(signature, expected)

    def create_session(self, account_id: str, old_session_id: str | None = None) -> tuple[str, str, dict]:
        now = utc_now()
        session_id = secrets.token_urlsafe(32)
        csrf_context = secrets.token_urlsafe(24)
        csrf_token = self.csrf_token(csrf_context)
        csrf_verifier = self.verifier_hash(csrf_context)
        with self.store.transaction() as connection:
            if old_session_id:
                connection.execute(
                    "UPDATE sessions SET revoked=1 WHERE account_id=(SELECT account_id FROM sessions WHERE id=? AND revoked=0)",
                    (old_session_id,),
                )
            connection.execute(
                "INSERT INTO sessions(id,account_id,verifier,csrf_verifier,created_at,last_active_at,expires_at,absolute_expires_at,revoked)"
                " VALUES(?,?,?,?,?,?,?,?,0)",
                (
                    self.verifier_hash(session_id), account_id, self.verifier_hash(session_id),
                    csrf_verifier, iso(now), iso(now), iso(now + timedelta(seconds=self.idle_seconds)),
                    iso(now + timedelta(seconds=self.absolute_seconds)),
                ),
            )
        return session_id, csrf_token, {"Max-Age": self.idle_seconds}

    def get_session(self, session_cookie: str | None) -> tuple[str, str] | None:
        if not isinstance(session_cookie, str) or not session_cookie:
            return None
        verifier = self.verifier_hash(session_cookie)
        now = utc_now()
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT account_id,csrf_verifier,expires_at,absolute_expires_at,revoked FROM sessions WHERE verifier=?",
                (verifier,),
            ).fetchone()
        if row is None or row["revoked"] or iso(now) >= row["expires_at"] or iso(now) >= row["absolute_expires_at"]:
            return None
        with self.store.transaction() as connection:
            connection.execute(
                "UPDATE sessions SET last_active_at=?,expires_at=? WHERE verifier=?",
                (iso(now), iso(now + timedelta(seconds=self.idle_seconds)), verifier),
            )
        return row["account_id"], row["csrf_verifier"]

    def revoke_session(self, session_cookie: str) -> None:
        verifier = self.verifier_hash(session_cookie)
        with self.store.transaction() as connection:
            connection.execute("UPDATE sessions SET revoked=1 WHERE verifier=?", (verifier,))

    def revoke_account_sessions(self, account_id: str, except_verifier: str | None = None) -> None:
        with self.store.transaction() as connection:
            if except_verifier:
                connection.execute("UPDATE sessions SET revoked=1 WHERE account_id=? AND verifier<>?", (account_id, except_verifier))
            else:
                connection.execute("UPDATE sessions SET revoked=1 WHERE account_id=?", (account_id,))
