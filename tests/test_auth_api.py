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
