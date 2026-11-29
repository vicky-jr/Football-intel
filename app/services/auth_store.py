"""Password-based accounts and opaque server-side sessions for Football Intel.

The store never persists raw session or CSRF tokens. Passwords use PBKDF2-HMAC-SHA256
with a per-account random salt. Email verification, password reset and MFA remain
separate release requirements before a public production launch.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_DEFAULT_ITERATIONS = 600_000
_DUMMY_SALT = b"football-intel-auth-dummy-salt"
_SECURITY_EVENT_RETENTION_DAYS = 180
_SECURITY_EVENT_TYPES = frozenset(["account_registered","login_succeeded","login_failed","login_rate_limited","session_created","session_revoked","signed_out","csrf_validation_failed"])


class AccountAlreadyExistsError(ValueError):
    """Raised when the normalized email address is already registered."""


class AuthRateLimitError(ValueError):
    """Raised when an authentication identifier exceeds its attempt budget."""


class AuthStore:
    """SQLite-backed identity, session, CSRF and authentication-attempt store."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        password_iterations: int = _DEFAULT_ITERATIONS,
        session_hours: int = 12,
        max_attempts: int = 5,
        attempt_window_minutes: int = 15,
    ) -> None:
        if not 100_000 <= password_iterations <= 2_000_000:
            raise ValueError("password_iterations must be between 100000 and 2000000")
        if not 1 <= session_hours <= 24 * 30:
            raise ValueError("session_hours must be between 1 and 720")
        if not 3 <= max_attempts <= 20:
            raise ValueError("max_attempts must be between 3 and 20")
        if not 1 <= attempt_window_minutes <= 1440:
            raise ValueError("attempt_window_minutes must be between 1 and 1440")
        self.database_path = str(database_path)
        self.password_iterations = password_iterations
        self.session_hours = session_hours
        self.max_attempts = max_attempts
        self.attempt_window_minutes = attempt_window_minutes
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database_path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA busy_timeout = 30000")
        return db

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db = self._connect()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _initialize(self) -> None:
        with self._connection() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS auth_users (
                    user_id TEXT PRIMARY KEY,
                    email_normalized TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    password_salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL,
                    password_iterations INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    disabled_at TEXT
                );

                CREATE TABLE IF NOT EXISTS auth_sessions (
                    session_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES auth_users(user_id) ON DELETE CASCADE,
                    token_hash TEXT NOT NULL UNIQUE,
                    csrf_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_auth_sessions_user
                    ON auth_sessions(user_id, expires_at);

                CREATE TABLE IF NOT EXISTS auth_attempts (
                    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rate_key_hash TEXT NOT NULL,
                    attempted_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_auth_attempts_key_time
                    ON auth_attempts(rate_key_hash, attempted_at);

                CREATE TABLE IF NOT EXISTS auth_security_events (
                    event_id TEXT PRIMARY KEY,
                    user_id TEXT REFERENCES auth_users(user_id) ON DELETE CASCADE,
                    event_type TEXT NOT NULL CHECK (event_type IN ('account_registered', 'login_succeeded', 'login_failed', 'login_rate_limited', 'session_created', 'session_revoked', 'signed_out', 'csrf_validation_failed')),
                    occurred_at TEXT NOT NULL,
                    session_id TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_auth_security_events_user_time
                    ON auth_security_events(user_id, occurred_at DESC);
                """
            )

    @staticmethod
    def normalize_email(email: str) -> str:
        if not isinstance(email, str):
            raise ValueError("email is required")
        normalized = email.strip().casefold()
        if len(normalized) > 254 or not _EMAIL_RE.fullmatch(normalized):
            raise ValueError("enter a valid email address")
        return normalized

    @staticmethod
    def validate_password(password: str) -> None:
        if not isinstance(password, str) or not 12 <= len(password) <= 256:
            raise ValueError("password must contain between 12 and 256 characters")

    @staticmethod
    def _password_digest(password: str, salt: bytes, iterations: int) -> bytes:
        return hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, iterations, dklen=32
        )

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _safe_user(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        return {
            "user_id": row["user_id"],
            "email": row["email_normalized"],
            "display_name": row["display_name"],
            "created_at": row["created_at"],
        }

    @staticmethod
    def rate_key(identifier: str, remote_address: str | None = None) -> str:
        """Return an opaque limiter key; raw email/IP values are not stored."""
        material = f"{identifier.strip().casefold()}|{remote_address or 'unknown'}"
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def is_rate_limited(self, rate_key_hash: str, *, now: datetime | None = None) -> bool:
        current = now or datetime.now(timezone.utc)
        cutoff = (current - timedelta(minutes=self.attempt_window_minutes)).isoformat()
        with self._connection() as db:
            db.execute("DELETE FROM auth_attempts WHERE attempted_at < ?", (cutoff,))
            row = db.execute(
                "SELECT COUNT(*) AS attempts FROM auth_attempts "
                "WHERE rate_key_hash = ? AND attempted_at >= ?",
                (rate_key_hash, cutoff),
            ).fetchone()
        return int(row["attempts"]) >= self.max_attempts

    def record_failed_attempt(
        self, rate_key_hash: str, *, now: datetime | None = None
    ) -> None:
        current = now or datetime.now(timezone.utc)
        cutoff = (current - timedelta(minutes=self.attempt_window_minutes)).isoformat()
        with self._connection() as db:
            db.execute("DELETE FROM auth_attempts WHERE attempted_at < ?", (cutoff,))
            db.execute(
                "INSERT INTO auth_attempts(rate_key_hash, attempted_at) VALUES (?, ?)",
                (rate_key_hash, current.isoformat()),
            )

    def clear_attempts(self, rate_key_hash: str) -> None:
        with self._connection() as db:
            db.execute("DELETE FROM auth_attempts WHERE rate_key_hash = ?", (rate_key_hash,))

    def register_user(
        self, email: str, password: str, display_name: str = ""
    ) -> dict[str, Any]:
        normalized = self.normalize_email(email)
        self.validate_password(password)
        if not isinstance(display_name, str) or len(display_name.strip()) > 80:
            raise ValueError("display_name must be at most 80 characters")
        name = display_name.strip() or normalized.split("@", 1)[0][:80]
        salt = secrets.token_bytes(16)
        digest = self._password_digest(password, salt, self.password_iterations)
        user_id = str(uuid4())
        created_at = datetime.now(timezone.utc).isoformat()
        with self._connection() as db:
            try:
                db.execute(
                    """
                    INSERT INTO auth_users(
                        user_id, email_normalized, display_name, password_salt,
                        password_hash, password_iterations, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id, normalized, name, salt, digest,
                        self.password_iterations, created_at,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise AccountAlreadyExistsError("an account with this email already exists") from exc
            row = db.execute("SELECT * FROM auth_users WHERE user_id = ?", (user_id,)).fetchone()
            self._insert_security_event(db, user_id, "account_registered", occurred_at=datetime.fromisoformat(created_at))
        return self._safe_user(row)

    def authenticate_password(self, email: str, password: str) -> dict[str, Any] | None:
        try:
            normalized = self.normalize_email(email)
        except ValueError:
            normalized = ""
        if not isinstance(password, str):
            password = ""
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM auth_users WHERE email_normalized = ?",
                (normalized,),
            ).fetchone()
        if row is None:
            self._password_digest(password, _DUMMY_SALT, self.password_iterations)
            return None
        expected = bytes(row["password_hash"])
        actual = self._password_digest(
            password, bytes(row["password_salt"]), int(row["password_iterations"])
        )
        if not hmac.compare_digest(actual, expected) or row["disabled_at"] is not None:
            return None
        return self._safe_user(row)

    def create_session(self, user_id: str) -> dict[str, Any]:
        session_token = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        expires = now + timedelta(hours=self.session_hours)
        session_id = str(uuid4())
        with self._connection() as db:
            user = db.execute(
                "SELECT user_id FROM auth_users WHERE user_id = ? AND disabled_at IS NULL",
                (user_id,),
            ).fetchone()
            if user is None:
                raise ValueError("account is unavailable")
            db.execute(
                """
                INSERT INTO auth_sessions(
                    session_id, user_id, token_hash, csrf_hash, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id, user_id, self._token_hash(session_token),
                    self._token_hash(csrf_token), now.isoformat(), expires.isoformat(),
                ),
            )
            self._insert_security_event(db, user_id, "session_created", session_id, now)
        return {
            "session_token": session_token,
            "csrf_token": csrf_token,
            "expires_at": expires.isoformat(),
        }

    def session_for_token(self, session_token: str | None) -> dict[str, Any] | None:
        if not isinstance(session_token, str) or not 20 <= len(session_token) <= 256:
            return None
        token_hash = self._token_hash(session_token)
        now = datetime.now(timezone.utc).isoformat()
        with self._connection() as db:
            row = db.execute(
                """
                SELECT s.session_id, s.user_id, s.csrf_hash, s.expires_at,
                       u.email_normalized, u.display_name, u.created_at,
                       u.disabled_at
                FROM auth_sessions AS s
                JOIN auth_users AS u ON u.user_id = s.user_id
                WHERE s.token_hash = ? AND s.revoked_at IS NULL
                  AND s.expires_at > ? AND u.disabled_at IS NULL
                """,
                (token_hash, now),
            ).fetchone()
        if row is None:
            return None
        return {
            "session_id": row["session_id"],
            "csrf_hash": row["csrf_hash"],
            "expires_at": row["expires_at"],
            "user": self._safe_user(row),
        }

    def verify_csrf(
        self, session: dict[str, Any], cookie_token: str | None, header_token: str | None
    ) -> bool:
        if (
            not isinstance(cookie_token, str)
            or not isinstance(header_token, str)
            or not cookie_token
            or not header_token
            or len(cookie_token) > 256
            or len(header_token) > 256
            or not hmac.compare_digest(cookie_token, header_token)
        ):
            return False
        supplied_hash = self._token_hash(cookie_token)
        return hmac.compare_digest(supplied_hash, str(session["csrf_hash"]))

    def list_active_sessions(
        self,
        user_id: str,
        *,
        current_session_id: str | None = None,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """List active sessions for one account without exposing token material."""
        current = now or datetime.now(timezone.utc)
        with self._connection() as db:
            rows = db.execute(
                """
                SELECT session_id, created_at, expires_at
                FROM auth_sessions
                WHERE user_id = ? AND revoked_at IS NULL AND expires_at > ?
                ORDER BY created_at DESC
                """,
                (user_id, current.isoformat()),
            ).fetchall()
        return [
            {
                "session_id": row["session_id"],
                "created_at": row["created_at"],
                "expires_at": row["expires_at"],
                "is_current": row["session_id"] == current_session_id,
            }
            for row in rows
        ]

    def revoke_session_by_id(self, user_id: str, session_id: str) -> bool:
        """Revoke one active session only when it belongs to the supplied account."""
        if not isinstance(user_id, str) or not user_id or not isinstance(session_id, str) or not session_id:
            return False
        now = datetime.now(timezone.utc)
        with self._connection() as db:
            cursor = db.execute(
                """
                UPDATE auth_sessions SET revoked_at = ?
                WHERE user_id = ? AND session_id = ?
                  AND revoked_at IS NULL AND expires_at > ?
                """,
                (now.isoformat(), user_id, session_id, now.isoformat()),
            )
            if cursor.rowcount:
                self._insert_security_event(db, user_id, "session_revoked", session_id, now)
        return cursor.rowcount > 0

    def revoke_session(
        self, session_token: str | None, *, event_type: str = "session_revoked"
    ) -> bool:
        if not isinstance(session_token, str) or not session_token:
            return False
        if event_type not in _SECURITY_EVENT_TYPES:
            raise ValueError("unsupported security event type")
        now = datetime.now(timezone.utc)
        with self._connection() as db:
            row = db.execute(
                "SELECT user_id, session_id FROM auth_sessions "
                "WHERE token_hash = ? AND revoked_at IS NULL",
                (self._token_hash(session_token),),
            ).fetchone()
            if row is None:
                return False
            cursor = db.execute(
                "UPDATE auth_sessions SET revoked_at = ? "
                "WHERE token_hash = ? AND revoked_at IS NULL",
                (now.isoformat(), self._token_hash(session_token)),
            )
            if cursor.rowcount:
                self._insert_security_event(
                    db, row["user_id"], event_type, row["session_id"], now
                )
        return cursor.rowcount > 0

    def revoke_user_sessions(self, user_id: str) -> int:
        with self._connection() as db:
            cursor = db.execute(
                "UPDATE auth_sessions SET revoked_at = ? "
                "WHERE user_id = ? AND revoked_at IS NULL",
                (datetime.now(timezone.utc).isoformat(), user_id),
            )
        return cursor.rowcount

    @staticmethod
    def _insert_security_event(
        db: sqlite3.Connection,
        user_id: str | None,
        event_type: str,
        session_id: str | None = None,
        occurred_at: datetime | None = None,
    ) -> None:
        """Insert a bounded-retention event without request identifiers or secrets."""
        if event_type not in _SECURITY_EVENT_TYPES:
            raise ValueError("unsupported security event type")
        current = occurred_at or datetime.now(timezone.utc)
        cutoff = (current - timedelta(days=_SECURITY_EVENT_RETENTION_DAYS)).isoformat()
        db.execute("DELETE FROM auth_security_events WHERE occurred_at < ?", (cutoff,))
        db.execute(
            """
            INSERT INTO auth_security_events(event_id, user_id, event_type, occurred_at, session_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (str(uuid4()), user_id, event_type, current.isoformat(), session_id),
        )

    def record_security_event(
        self,
        user_id: str | None,
        event_type: str,
        *,
        session_id: str | None = None,
        occurred_at: datetime | None = None,
    ) -> None:
        """Record a controlled security event; never pass user-supplied metadata here."""
        with self._connection() as db:
            self._insert_security_event(db, user_id, event_type, session_id, occurred_at)

    def user_id_for_email(self, email: str) -> str | None:
        """Resolve a normalized email to an internal ID for private audit attribution."""
        try:
            normalized = self.normalize_email(email)
        except ValueError:
            return None
        with self._connection() as db:
            row = db.execute(
                "SELECT user_id FROM auth_users WHERE email_normalized = ?",
                (normalized,),
            ).fetchone()
        return row["user_id"] if row else None

    def list_security_events(
        self,
        user_id: str,
        *,
        limit: int = 50,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Return recent events for one account; no IP, email, token or free-form metadata."""
        if not isinstance(user_id, str) or not user_id:
            return []
        if not 1 <= int(limit) <= 100:
            raise ValueError("limit must be between 1 and 100")
        current = now or datetime.now(timezone.utc)
        cutoff = (current - timedelta(days=_SECURITY_EVENT_RETENTION_DAYS)).isoformat()
        with self._connection() as db:
            db.execute("DELETE FROM auth_security_events WHERE occurred_at < ?", (cutoff,))
            rows = db.execute(
                """
                SELECT event_id, event_type, occurred_at
                FROM auth_security_events
                WHERE user_id = ? AND occurred_at >= ?
                ORDER BY occurred_at DESC, event_id DESC
                LIMIT ?
                """,
                (user_id, cutoff, int(limit)),
            ).fetchall()
        return [
            {
                "event_id": row["event_id"],
                "event_type": row["event_type"],
                "occurred_at": row["occurred_at"],
            }
            for row in rows
        ]

    def export_security_events(
        self,
        user_id: str,
        *,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Return all retained account security events without session/token data."""
        if not isinstance(user_id, str) or not user_id:
            return []
        current = now or datetime.now(timezone.utc)
        cutoff = (current - timedelta(days=_SECURITY_EVENT_RETENTION_DAYS)).isoformat()
        with self._connection() as db:
            db.execute("DELETE FROM auth_security_events WHERE occurred_at < ?", (cutoff,))
            rows = db.execute(
                """
                SELECT event_id,event_type,occurred_at
                FROM auth_security_events
                WHERE user_id=? AND occurred_at>=?
                ORDER BY occurred_at DESC,event_id DESC
                """,
                (user_id, cutoff),
            ).fetchall()
        return [
            {
                "event_id": row["event_id"],
                "event_type": row["event_type"],
                "occurred_at": row["occurred_at"],
            }
            for row in rows
        ]

    def delete_account(self, user_id: str, password: str) -> dict[str, int] | None:
        """Re-authenticate and atomically delete an account plus all known private records.

        Shared provider observations, shared bookmaker reference data and global
        taxonomies are deliberately retained. Unknown tables are never deleted.
        """
        if not isinstance(user_id, str) or not user_id.strip():
            return None
        if not isinstance(password, str) or not password or len(password) > 256:
            return None

        with self._connection() as db:
            user = db.execute(
                "SELECT user_id,password_salt,password_hash,password_iterations "
                "FROM auth_users WHERE user_id=?",
                (user_id,),
            ).fetchone()
            if user is None:
                return None
            actual = self._password_digest(
                password,
                bytes(user["password_salt"]),
                int(user["password_iterations"]),
            )
            if not hmac.compare_digest(actual, bytes(user["password_hash"])):
                return None

            def table_columns(table: str) -> set[str]:
                # Table identifiers below are static application-owned constants.
                return {
                    str(row["name"])
                    for row in db.execute(f'PRAGMA table_info("{table}")').fetchall()
                }

            def count_rows(table: str, where_sql: str, params: tuple[Any, ...]) -> int:
                if not table_columns(table):
                    return 0
                row = db.execute(
                    f'SELECT COUNT(*) AS total FROM "{table}" WHERE {where_sql}',
                    params,
                ).fetchone()
                return int(row["total"])

            counts: dict[str, int] = {}
            counts["auth_sessions"] = count_rows(
                "auth_sessions", "user_id=?", (user_id,)
            )
            counts["auth_security_events"] = count_rows(
                "auth_security_events", "user_id=?", (user_id,)
            )
            counts["bet_slip_submissions"] = count_rows(
                "bet_slip_submissions", "owner_id=?", (user_id,)
            )
            counts["risk_entries"] = count_rows(
                "risk_entries", "user_id=?", (user_id,)
            )
            counts["analyst_projects"] = count_rows(
                "analyst_projects", "owner_id=?", (user_id,)
            )
            counts["analyst_notes"] = count_rows(
                "analyst_notes",
                "project_id IN (SELECT project_id FROM analyst_projects WHERE owner_id=?)",
                (user_id,),
            )
            counts["analyst_watchlist"] = count_rows(
                "analyst_watchlist",
                "project_id IN (SELECT project_id FROM analyst_projects WHERE owner_id=?)",
                (user_id,),
            )
            counts["alert_rules"] = count_rows(
                "alert_rules", "owner_id=?", (user_id,)
            )
            counts["alert_events"] = count_rows(
                "alert_events",
                "rule_id IN (SELECT rule_id FROM alert_rules WHERE owner_id=?)",
                (user_id,),
            )

            for table, column in (
                ("bet_slip_submissions", "owner_id"),
                ("analyst_projects", "owner_id"),
                ("alert_rules", "owner_id"),
                ("risk_entries", "user_id"),
            ):
                if column in table_columns(table):
                    db.execute(
                        f'DELETE FROM "{table}" WHERE "{column}"=?',
                        (user_id,),
                    )

            # Sessions and security events are removed by the auth_users
            # foreign-key cascades in this same transaction.
            cursor = db.execute("DELETE FROM auth_users WHERE user_id=?", (user_id,))
            if cursor.rowcount != 1:
                raise RuntimeError("account deletion did not remove exactly one user")
            counts["auth_users"] = cursor.rowcount
        return counts

