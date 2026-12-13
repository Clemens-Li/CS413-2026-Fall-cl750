"""Password, session, rate-limit, and CSRF authentication layer."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
import unicodedata

from itsdangerous import BadData, URLSafeTimedSerializer
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher, exceptions as argon2_exceptions

from .errors import ApiError
from .store import SQLiteStore

USERNAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{2,31}\Z")
BLOCKLIST = {"password", "password123", "123456789012345", "correct-horse-battery-staple", "letmein123456789",
             "lambda-studio-2026", "cs413-lambda-studio", "lambda-studio-password"}
CSRF_SECONDS = 600
SESSION_RE = re.compile(r"[A-Za-z0-9_-]{43}")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime) -> str:
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def normalize_username(username: str) -> str:
    if not isinstance(username, str):
        raise ApiError(400, "invalid_request", "Username must be a string.")
    normalized = username.strip()
    if not USERNAME_RE.fullmatch(normalized):
        raise ApiError(400, "invalid_username", "Use 3-32 ASCII letters, digits, underscores, or hyphens, starting with a letter or digit.")
    return normalized


def valid_text(value: str) -> bool:
    try:
        value.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


def normalize_password(password: str) -> str:
    if not isinstance(password, str):
        raise ApiError(400, "invalid_request", "Password must be a string.")
    if not valid_text(password):
        raise ApiError(400, "invalid_request", "Password must contain valid Unicode.")
    normalized = unicodedata.normalize("NFC", password)
    if len(normalized) < 15:
        raise ApiError(400, "password_too_short", "Password must contain at least 15 Unicode code points.")
    if len(normalized) > 256:
        raise ApiError(400, "password_too_long", "Password must contain no more than 256 Unicode code points.")
    if normalized.strip().casefold() in BLOCKLIST:
        raise ApiError(400, "password_blocklisted", "Choose a less common password.")
    return normalized


def login_password(password: object) -> str | None:
    """NFC-normalize a sign-in password, rejecting extremes before any hash operation."""
    if not isinstance(password, str) or not valid_text(password):
        return None
    normalized = unicodedata.normalize("NFC", password)
    if len(normalized) < 15 or len(normalized) > 256:
        return None
    return normalized


class AttemptThrottle:
    """Bounded delays for repeated failures.

    The first failure is counted but not delayed. Later failures wait between
    2 and 60 seconds. A delay that is already running is not extended, and it
    expires on its own, so failures cannot permanently lock an account.
    """

    def __init__(self) -> None:
        self._failures: dict[str, tuple[int, float]] = {}
        self._windows: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()
        self.clock = time.monotonic

    def attempt(self, *limits: tuple[str, int]) -> int:
        """Fixed windows count all attempts, including duplicates and successes."""
        with self._lock:
            now = self.clock()
            pending = {}
            for key, maximum in limits:
                count, end = self._windows.get(key, (0, now + 60))
                if now >= end:
                    count, end = 0, now + 60
                if count >= maximum:
                    return max(1, int(end - now + 0.999))
                pending[key] = (count + 1, end)
            self._windows.update(pending)
            return 0

    def retry_after(self, key: str) -> int:
        with self._lock:
            until = self._failures.get(key, (0, 0.0))[1]
            remaining = until - self.clock()
            if remaining > 0:
                return max(1, int(remaining + 0.999))
        return 0

    def failure(self, key: str) -> None:
        with self._lock:
            failures, until = self._failures.get(key, (0, 0.0))
            now = self.clock()
            if until > now:
                return
            failures += 1
            if failures < 2:
                self._failures[key] = (failures, 0.0)
                return
            delay = min(60, 2 ** min(failures - 1, 6))
            self._failures[key] = (failures, now + delay)

    def success(self, *keys: str) -> None:
        with self._lock:
            for key in keys:
                self._failures.pop(key, None)


class AuthLayer:
    def __init__(self, store: SQLiteStore, secret: str, idle_minutes: int = 30, absolute_hours: int = 12) -> None:
        self.store = store
        self.secret = secret.encode("utf-8")
        self.anonymous_signer = URLSafeTimedSerializer(secret, salt="studio-anonymous-csrf")
        self.csrf_signer = URLSafeTimedSerializer(secret, salt="studio-csrf-token")
        self.idle_seconds = idle_minutes * 60
        self.absolute_seconds = absolute_hours * 3600
        self.hasher = PasswordHasher(memory_cost=19456, time_cost=2, parallelism=1)
        self.throttle = AttemptThrottle()
        self.dummy_verifier = self.hasher.hash(secrets.token_urlsafe(32))

    def verify_password(self, password: str, verifier: str) -> bool:
        if not isinstance(verifier, str) or not verifier.startswith("$argon2id$"):
            return False
        try:
            return bool(self.hasher.verify(verifier, password))
        except (argon2_exceptions.VerificationError, ValueError, TypeError):
            return False

    def needs_rehash(self, verifier: str) -> bool:
        try:
            return self.hasher.check_needs_rehash(verifier)
        except (argon2_exceptions.VerificationError, ValueError, TypeError):
            return True

    def verifier_hash(self, value: str) -> str:
        return hashlib.sha256(value.encode("ascii")).hexdigest()

    def hashes_equal(self, left: str, right: str) -> bool:
        try:
            return hmac.compare_digest(left, right)
        except (TypeError, ValueError):
            return False

    def csrf_token(self, context: str) -> str:
        return self.csrf_signer.dumps(context)

    def valid_csrf_token(self, token: str | None, *, anonymous: str | None = None,
                         session_verifier: str | None = None) -> bool:
        if not token or not token.isascii() or len(token) > 512:
            return False
        try:
            context = self.csrf_signer.loads(token, max_age=CSRF_SECONDS)
            if not isinstance(context, str) or not context.isascii():
                return False
            if session_verifier is not None:
                return self.hashes_equal(self.verifier_hash(context), session_verifier)
            if not anonymous or not self.hashes_equal(context, anonymous):
                return False
            self.anonymous_signer.loads(anonymous, max_age=CSRF_SECONDS)
            return True
        except BadData:
            return False

    def _insert_session(self, connection, account_id: str) -> tuple[str, str]:
        now = utc_now()
        session_id = secrets.token_urlsafe(32)
        csrf_context = self.session_context(session_id)
        csrf_token = self.csrf_token(csrf_context)
        verifier = self.verifier_hash(session_id)
        connection.execute(
            "INSERT INTO sessions(id,account_id,verifier,csrf_verifier,created_at,last_active_at,expires_at,absolute_expires_at,revoked)"
            " VALUES(?,?,?,?,?,?,?,?,0)",
            (
                verifier, account_id, verifier, self.verifier_hash(csrf_context),
                iso(now), iso(now), iso(now + timedelta(seconds=self.idle_seconds)),
                iso(now + timedelta(seconds=self.absolute_seconds)),
            ),
        )
        return session_id, csrf_token

    def login_session(self, account_id: str, password: str, verifier: str, presented_cookie: str | None) -> tuple[str, str]:
        replacement = self.hasher.hash(password) if self.needs_rehash(verifier) else None
        with self.store.transaction() as connection:
            # A concurrent password change must invalidate verification done before this lock.
            row = connection.execute("SELECT password_verifier FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not row or not self.hashes_equal(row[0], verifier):
                raise ApiError(401, "invalid_credentials", "Username or password is invalid.")
            if replacement is not None:
                connection.execute(
                    "UPDATE accounts SET password_verifier=?,updated_at=? WHERE id=?",
                    (replacement, iso(utc_now()), account_id),
                )
            if presented_cookie and SESSION_RE.fullmatch(presented_cookie):
                connection.execute(
                    "UPDATE sessions SET revoked=1 WHERE verifier=?",
                    (self.verifier_hash(presented_cookie),),
                )
            return self._insert_session(connection, account_id)

    def change_password(self, account_id: str, previous: str, password_verifier: str) -> tuple[str, str]:
        with self.store.transaction() as connection:
            updated = connection.execute(
                "UPDATE accounts SET password_verifier=?,updated_at=? WHERE id=? AND password_verifier=?",
                (password_verifier, iso(utc_now()), account_id, previous),
            )
            if updated.rowcount != 1:
                raise ApiError(401, "authentication_required", "Sign in to continue.")
            connection.execute("UPDATE sessions SET revoked=1 WHERE account_id=?", (account_id,))
            return self._insert_session(connection, account_id)

    def session_context(self, session_cookie: str) -> str:
        return hmac.new(self.secret, b"csrf-session:" + session_cookie.encode("ascii"), hashlib.sha256).hexdigest()

    def anonymous_context(self) -> str:
        return self.anonymous_signer.dumps(secrets.token_urlsafe(24))

    def refresh_session_csrf(self, session_cookie: str) -> str | None:
        verifier = self.verifier_hash(session_cookie)
        context = self.session_context(session_cookie)
        token = self.csrf_token(context)
        with self.store.transaction() as connection:
            updated = connection.execute(
                "UPDATE sessions SET csrf_verifier=? WHERE verifier=? AND revoked=0",
                (self.verifier_hash(context), verifier),
            )
            if updated.rowcount != 1:
                return None
        return token

    def get_session(self, session_cookie: str | None) -> tuple[str, str] | None:
        if not isinstance(session_cookie, str) or not SESSION_RE.fullmatch(session_cookie):
            return None
        verifier = self.verifier_hash(session_cookie)
        now = utc_now()
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT account_id,csrf_verifier,expires_at,absolute_expires_at,revoked FROM sessions WHERE verifier=?",
                (verifier,),
            ).fetchone()
        if row is None or row["revoked"]:
            return None
        try:
            expires_at = parse_iso(row["expires_at"])
            absolute_expires_at = parse_iso(row["absolute_expires_at"])
        except (AttributeError, TypeError, ValueError):
            return None
        if expires_at.tzinfo is None or absolute_expires_at.tzinfo is None:
            return None
        if now >= expires_at or now >= absolute_expires_at:
            return None
        idle_until = min(now + timedelta(seconds=self.idle_seconds), absolute_expires_at)
        with self.store.transaction() as connection:
            updated = connection.execute(
                "UPDATE sessions SET last_active_at=?,expires_at=? WHERE verifier=? AND revoked=0",
                (iso(now), iso(idle_until), verifier),
            )
            if updated.rowcount != 1:
                return None
        return row["account_id"], row["csrf_verifier"]

    def revoke_session(self, session_cookie: str | None) -> None:
        if not session_cookie:
            return
        verifier = self.verifier_hash(session_cookie)
        with self.store.transaction() as connection:
            connection.execute("UPDATE sessions SET revoked=1 WHERE verifier=?", (verifier,))
