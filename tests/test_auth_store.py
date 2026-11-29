from datetime import datetime, timedelta, timezone
import sqlite3
import pytest
from app.services.auth_store import AccountAlreadyExistsError, AuthStore

PASSWORD = "A very strong password with numbers 482!"

def test_registration_normalizes_email_and_stores_only_a_password_hash(tmp_path):
    path = tmp_path / "auth.sqlite3"
    store = AuthStore(path, password_iterations=100_000)
    user = store.register_user("  Person@Example.COM ", PASSWORD, "Researcher")
    assert user["email"] == "person@example.com"
    assert user["display_name"] == "Researcher"
    assert "password" not in user
    with sqlite3.connect(path) as db:
        row = db.execute("SELECT email_normalized, password_salt, password_hash FROM auth_users").fetchone()
    assert row[0] == "person@example.com"
    assert PASSWORD.encode() not in bytes(row[2])
    assert bytes(row[1]) and bytes(row[2])
    with pytest.raises(AccountAlreadyExistsError):
        store.register_user("person@example.com", PASSWORD)

def test_password_validation_and_authentication_are_conservative(tmp_path):
    store = AuthStore(tmp_path / "auth.sqlite3", password_iterations=100_000)
    with pytest.raises(ValueError):
        store.register_user("not-an-email", PASSWORD)
    with pytest.raises(ValueError):
        store.register_user("person@example.com", "short")
    user = store.register_user("person@example.com", PASSWORD)
    assert store.authenticate_password("person@example.com", "wrong password") is None
    assert store.authenticate_password("missing@example.com", PASSWORD) is None
    authenticated = store.authenticate_password("PERSON@example.com", PASSWORD)
    assert authenticated["user_id"] == user["user_id"]

def test_session_tokens_are_opaque_csrf_bound_and_revocable(tmp_path):
    path = tmp_path / "auth.sqlite3"
    store = AuthStore(path, password_iterations=100_000)
    user = store.register_user("person@example.com", PASSWORD)
    issued = store.create_session(user["user_id"])
    session = store.session_for_token(issued["session_token"])
    assert session["user"]["user_id"] == user["user_id"]
    assert issued["session_token"] not in session["csrf_hash"]
    assert store.verify_csrf(session, issued["csrf_token"], issued["csrf_token"])
    assert not store.verify_csrf(session, issued["csrf_token"], "attacker-token")
    assert not store.verify_csrf(session, issued["csrf_token"], None)
    with sqlite3.connect(path) as db:
        stored = db.execute("SELECT token_hash FROM auth_sessions").fetchone()[0]
    assert issued["session_token"] != stored
    assert store.revoke_session(issued["session_token"]) is True
    assert store.session_for_token(issued["session_token"]) is None
    assert store.revoke_session(issued["session_token"]) is False

def test_session_expiration_and_user_session_revocation(tmp_path):
    store = AuthStore(tmp_path / "auth.sqlite3", password_iterations=100_000)
    user = store.register_user("person@example.com", PASSWORD)
    issued = store.create_session(user["user_id"])
    with sqlite3.connect(store.database_path) as db:
        db.execute("UPDATE auth_sessions SET expires_at = ?", ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),))
    assert store.session_for_token(issued["session_token"]) is None
    second = store.create_session(user["user_id"])
    assert store.revoke_user_sessions(user["user_id"]) == 2
    assert store.session_for_token(second["session_token"]) is None

def test_authentication_attempt_limiter_uses_opaque_keys(tmp_path):
    store = AuthStore(tmp_path / "auth.sqlite3", password_iterations=100_000, max_attempts=3, attempt_window_minutes=15)
    key = store.rate_key("login:person@example.com", "192.0.2.10")
    assert store.is_rate_limited(key) is False
    for _ in range(3):
        store.record_failed_attempt(key)
    assert store.is_rate_limited(key) is True
    store.clear_attempts(key)
    assert store.is_rate_limited(key) is False
    with sqlite3.connect(store.database_path) as db:
        saved = db.execute("SELECT rate_key_hash FROM auth_attempts").fetchall()
    assert saved == []



def test_active_session_listing_is_scoped_and_never_exposes_token_material(tmp_path):
    store = AuthStore(tmp_path / "auth.sqlite3", password_iterations=100_000)
    user = store.register_user("person@example.com", PASSWORD)
    first = store.create_session(user["user_id"])
    second = store.create_session(user["user_id"])
    sessions = store.list_active_sessions(
        user["user_id"],
        current_session_id=second["session_token"],  # a raw token must not be treated as a session ID
    )
    assert len(sessions) == 2
    assert all(set(item) == {"session_id", "created_at", "expires_at", "is_current"} for item in sessions)
    assert not any(first["session_token"] in str(item) or second["session_token"] in str(item) for item in sessions)
    current = store.session_for_token(second["session_token"])
    sessions = store.list_active_sessions(
        user["user_id"],
        current_session_id=current["session_id"],
    )
    assert sum(item["is_current"] for item in sessions) == 1
    other_session = next(item for item in sessions if not item["is_current"])
    assert store.revoke_session_by_id(user["user_id"], other_session["session_id"]) is True
    assert store.session_for_token(first["session_token"]) is None
    assert store.session_for_token(second["session_token"]) is not None
    assert store.revoke_session_by_id(user["user_id"], other_session["session_id"]) is False


def test_session_revocation_requires_matching_account_owner(tmp_path):
    store = AuthStore(tmp_path / "auth.sqlite3", password_iterations=100_000)
    owner = store.register_user("owner@example.com", PASSWORD)
    another_user = store.register_user("another@example.com", PASSWORD)
    target = store.create_session(another_user["user_id"])
    target_id = store.session_for_token(target["session_token"])["session_id"]
    assert store.revoke_session_by_id(owner["user_id"], target_id) is False
    assert store.session_for_token(target["session_token"]) is not None



def test_security_events_are_account_scoped_secret_free_and_retention_bounded(tmp_path):
    path = tmp_path / "auth.sqlite3"
    store = AuthStore(path, password_iterations=100_000)
    owner = store.register_user("owner@example.com", PASSWORD)
    another = store.register_user("another@example.com", PASSWORD)
    session = store.create_session(owner["user_id"])
    store.create_session(another["user_id"])
    session_id = store.session_for_token(session["session_token"])["session_id"]

    store.record_security_event(owner["user_id"], "login_succeeded", session_id=session_id)
    store.record_security_event(owner["user_id"], "login_failed")
    store.record_security_event(None, "login_failed")
    owner_events = store.list_security_events(owner["user_id"])
    other_events = store.list_security_events(another["user_id"])

    assert {item["event_type"] for item in owner_events} >= {
        "account_registered", "session_created", "login_succeeded", "login_failed"
    }
    assert all(set(item) == {"event_id", "event_type", "occurred_at"} for item in owner_events)
    assert not any(another["user_id"] in str(item) for item in owner_events)
    assert {item["event_type"] for item in other_events} == {
        "account_registered", "session_created"
    }
    with sqlite3.connect(path) as db:
        columns = [row[1] for row in db.execute("PRAGMA table_info(auth_security_events)")]
        rows = db.execute(
            "SELECT event_type, user_id, session_id FROM auth_security_events"
        ).fetchall()
    assert "password" not in columns and "email" not in columns and "ip_address" not in columns
    assert session["session_token"] not in str(rows)
    assert session["csrf_token"] not in str(rows)

    old = datetime.now(timezone.utc) - timedelta(days=181)
    store.record_security_event(owner["user_id"], "login_failed", occurred_at=old)
    assert all(
        item["event_type"] != "login_failed" or item["occurred_at"] > old.isoformat()
        for item in store.list_security_events(owner["user_id"])
    )


def test_security_event_types_and_limits_are_validated(tmp_path):
    store = AuthStore(tmp_path / "auth.sqlite3", password_iterations=100_000)
    user = store.register_user("person@example.com", PASSWORD)
    with pytest.raises(ValueError):
        store.record_security_event(user["user_id"], "untrusted-event")
    with pytest.raises(ValueError):
        store.list_security_events(user["user_id"], limit=101)
