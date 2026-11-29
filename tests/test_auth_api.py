from uuid import uuid4
from fastapi.testclient import TestClient
from app.main import app
from app.api.features import alert_store, workspace_store

client = TestClient(app)
PASSWORD = "A very strong password with numbers 482!"

def _new_account():
    email = f"{uuid4().hex}@example.test"
    response = client.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD, "display_name": "Test Account"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "registered"
    assert "session_token" not in body and "csrf_token" not in body
    assert client.cookies.get("fi_session") and client.cookies.get("fi_csrf")
    return body["user"]

def test_auth_configuration_and_registration_login_logout():
    assert client.get("/api/v1/auth/config").status_code == 200
    user = _new_account()
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["user_id"] == user["user_id"]
    assert client.post("/api/v1/auth/logout").status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401
    login = client.post("/api/v1/auth/login", json={"email": user["email"], "password": PASSWORD})
    assert login.status_code == 200
    assert client.get("/api/v1/auth/me").json()["user"]["user_id"] == user["user_id"]

def test_authenticated_workspace_risk_and_alert_records_use_server_owner():
    user = _new_account()
    project_response = client.post("/api/v1/workspaces/projects", json={"owner_id": "attacker-chosen-owner", "name": "Private project"})
    assert project_response.status_code == 200
    project = project_response.json()
    assert project["owner_id"] == user["user_id"]
    listed = client.get("/api/v1/workspaces/projects?owner_id=attacker-chosen-owner")
    assert listed.status_code == 200
    assert all(item["owner_id"] == user["user_id"] for item in listed.json()["projects"])
    foreign = workspace_store.create_project("another-account", "Other account project")
    assert client.get(f"/api/v1/workspaces/projects/{foreign['project_id']}/notes").status_code == 404
    denied = client.post(f"/api/v1/workspaces/projects/{foreign['project_id']}/notes", json={"title": "Intrusion", "body": "Should not be stored"})
    assert denied.status_code == 404
    risk = client.post("/api/v1/risk/records", json={"user_id": "attacker-chosen-owner", "occurred_at": "2026-11-28T20:00:00+00:00", "stake": 10, "status": "open"})
    assert risk.status_code == 200
    assert risk.json()["user_id"] == user["user_id"]
    summary = client.get("/api/v1/risk/attacker-chosen-owner/summary", params={"since": "2026-11-28T00:00:00+00:00"})
    assert summary.status_code == 200
    assert summary.json()["user_id"] == user["user_id"]
    rule = client.post("/api/v1/alerts/rules", json={"owner_id": "attacker-chosen-owner", "provider_id": "provider-a", "comparable_market_key": "event|market|selection"})
    assert rule.status_code == 200
    assert rule.json()["owner_id"] == user["user_id"]
    foreign_rule = alert_store.create_rule(owner_id="another-account", provider_id="provider-a", comparable_market_key="private-market")
    denied_rule = client.post(f"/api/v1/alerts/rules/{foreign_rule['rule_id']}/enabled", json={"enabled": False})
    assert denied_rule.status_code == 404



def test_session_management_lists_current_session_and_revokes_only_owned_other_sessions():
    from app.api.auth import auth_store

    first_user = auth_store.register_user(f"{uuid4().hex}@example.test", PASSWORD)
    first_session = auth_store.create_session(first_user["user_id"])
    current_session = auth_store.create_session(first_user["user_id"])
    foreign_user = auth_store.register_user(f"{uuid4().hex}@example.test", PASSWORD)
    foreign_session = auth_store.create_session(foreign_user["user_id"])
    current_context = {
        "cookies": {
            "fi_session": current_session["session_token"],
            "fi_csrf": current_session["csrf_token"],
        }
    }

    session_client = TestClient(app)
    listing = session_client.get("/api/v1/auth/sessions", **current_context)
    assert listing.status_code == 200
    sessions = listing.json()["sessions"]
    assert listing.json()["active_count"] >= 2
    assert all("session_token" not in item and "csrf_token" not in item for item in sessions)
    current = next(item for item in sessions if item["is_current"])
    assert current["session_id"] == auth_store.session_for_token(current_session["session_token"])["session_id"]
    first = next(item for item in sessions if item["session_id"] == auth_store.session_for_token(first_session["session_token"])["session_id"])
    assert first["is_current"] is False

    current_revoke = session_client.post(
        f"/api/v1/auth/sessions/{current['session_id']}/revoke",
        **current_context,
    )
    assert current_revoke.status_code == 409

    foreign_id = auth_store.session_for_token(foreign_session["session_token"])["session_id"]
    foreign_revoke = session_client.post(
        f"/api/v1/auth/sessions/{foreign_id}/revoke",
        **current_context,
    )
    assert foreign_revoke.status_code == 404
    assert auth_store.session_for_token(foreign_session["session_token"]) is not None

    revoked = session_client.post(
        f"/api/v1/auth/sessions/{first['session_id']}/revoke",
        **current_context,
    )
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "session_revoked"
    assert auth_store.session_for_token(first_session["session_token"]) is None
    assert auth_store.session_for_token(current_session["session_token"]) is not None



def test_security_event_endpoint_is_private_and_records_authentication_failures():
    from app.api.auth import auth_store

    owner = auth_store.register_user(f"{uuid4().hex}@example.test", PASSWORD)
    another = auth_store.register_user(f"{uuid4().hex}@example.test", PASSWORD)
    owner_session = auth_store.create_session(owner["user_id"])
    another_session = auth_store.create_session(another["user_id"])
    session_client = TestClient(app)

    failed_login = session_client.post(
        "/api/v1/auth/login",
        json={"email": owner["email"], "password": "incorrect password"},
    )
    assert failed_login.status_code == 401
    owner_context = {
        "cookies": {
            "fi_session": owner_session["session_token"],
            "fi_csrf": owner_session["csrf_token"],
        }
    }
    another_context = {
        "cookies": {
            "fi_session": another_session["session_token"],
            "fi_csrf": another_session["csrf_token"],
        }
    }
    owner_history = session_client.get("/api/v1/auth/security-events", **owner_context)
    assert owner_history.status_code == 200
    events = owner_history.json()["events"]
    assert any(item["event_type"] == "login_failed" for item in events)
    assert any(item["event_type"] == "account_registered" for item in events)
    assert all(set(item) == {"event_id", "event_type", "occurred_at"} for item in events)
    assert owner_session["session_token"] not in owner_history.text
    assert owner_session["csrf_token"] not in owner_history.text
    assert owner["email"] not in owner_history.text

    other_history = session_client.get("/api/v1/auth/security-events", **another_context)
    assert other_history.status_code == 200
    assert not any(item["event_type"] == "login_failed" for item in other_history.json()["events"])
    assert session_client.get("/api/v1/auth/security-events").status_code == 401
    assert session_client.get(
        "/api/v1/auth/security-events?limit=101", **owner_context
    ).status_code == 422
