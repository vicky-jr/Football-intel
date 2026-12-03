from uuid import uuid4
from fastapi.testclient import TestClient
from app.main import app
from app.api.features import alert_store, risk_ledger, submission_store, workspace_store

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


def _seed_private_account_records(owner_id: str, label: str):
    project = workspace_store.create_project(owner_id, f"{label} research project", "Private project notes")
    note = workspace_store.add_note(
        project["project_id"], f"{label} evidence note", "Only this owner should receive it.",
        ["EVIDENCE-1"],
    )
    workspace_store.add_watchlist_item(
        project["project_id"], f"{label}-event", "event", f"{label} event"
    )
    risk = risk_ledger.record(
        owner_id, "2026-11-29T08:00:00+00:00", 25.0, "settled",
        net_result=10.0, metadata={"memo": f"{label} risk entry"},
    )
    rule = alert_store.create_rule(
        owner_id, "provider-test", f"{label}:market", threshold_percent=3.0
    )
    alert = alert_store.record_trigger(
        rule["rule_id"], f"{label}-dedupe", "2026-11-29T08:05:00+00:00",
        {"observed_price": 1.9, "memo": f"{label} alert"},
    )
    submission = submission_store.create(owner_id, {
        "submission_id": f"{uuid4().hex}-{label}-submission",
        "workflow_mode": "my_selections",
        "source_evidence": {
            "source_type": "text",
            "sha256": ("a" if label == "owner" else "b") * 64,
            "extracted_text": f"{label} private slip text",
        },
        "interpretation": {"selection_count": 1, "drafts": []},
    })
    return {
        "project": project,
        "note": note,
        "risk": risk,
        "rule": rule,
        "alert": alert,
        "submission": submission,
    }


def test_account_data_export_is_scoped_complete_and_excludes_auth_secrets():
    from app.api.auth import auth_store

    owner = auth_store.register_user(f"{uuid4().hex}@example.test", PASSWORD, "Owner")
    foreign = auth_store.register_user(f"{uuid4().hex}@example.test", PASSWORD, "Foreign")
    owner_session = auth_store.create_session(owner["user_id"])
    owner_records = _seed_private_account_records(owner["user_id"], "owner")
    _seed_private_account_records(foreign["user_id"], "foreign")
    auth_store.record_security_event(owner["user_id"], "login_succeeded")
    from app.api.features import prediction_ledger_for_owner
    prediction_ledger_for_owner(owner["user_id"]).record_forecast(
        forecast_id="export-forecast-owner",
        canonical_event_id="owner-event", sport="football", market_key="match_result",
        selection_key="home", predicted_at="2026-12-01T10:00:00Z",
        event_start="2026-12-01T18:00:00Z",
        probabilities={"home": 0.6, "draw": 0.2, "away": 0.2},
        model_id="baseline", model_version="1.0",
    )


    session_client = TestClient(app)
    context = {
        "cookies": {
            "fi_session": owner_session["session_token"],
            "fi_csrf": owner_session["csrf_token"],
        }
    }
    missing_session = session_client.get("/api/v1/auth/data-export")
    assert missing_session.status_code == 401

    response = session_client.get("/api/v1/auth/data-export", **context)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/json")
    assert "attachment" in response.headers["content-disposition"]
    assert response.headers["cache-control"] == "no-store"
    body = response.json()

    assert body["format"] == "football-intel-account-export"
    assert body["format_version"] == 1
    assert body["account"]["email"] == owner["email"]
    assert body["account"]["display_name"] == "Owner"

    submissions = body["data"]["bet_slip_submissions"]
    assert [item["forecast_id"] for item in body["data"]["prediction_ledger"]] == ["export-forecast-owner"]
    assert [item["submission_id"] for item in submissions] == [owner_records["submission"]["submission_id"]]
    assert submissions[0]["payload"]["source_evidence"]["extracted_text"] == "owner private slip text"

    projects = body["data"]["analyst_workspace"]["projects"]
    assert len(projects) == 1
    assert projects[0]["name"] == "owner research project"
    assert projects[0]["notes"][0]["title"] == "owner evidence note"
    assert projects[0]["watchlist"][0]["item_key"] == "owner-event"

    assert body["data"]["risk_ledger"][0]["metadata"]["memo"] == "owner risk entry"
    assert body["data"]["market_alerts"]["rules"][0]["comparable_market_key"] == "owner:market"
    assert body["data"]["market_alerts"]["events"][0]["result"]["memo"] == "owner alert"
    assert any(
        item["event_type"] == "login_succeeded"
        for item in body["data"]["security_events"]
    )

    serialised = response.text
    assert "foreign private slip text" not in serialised
    assert "foreign research project" not in serialised
    assert "foreign:market" not in serialised
    assert PASSWORD not in serialised
    assert owner_session["session_token"] not in serialised
    assert owner_session["csrf_token"] not in serialised
    assert "password_hash" not in str(body["account"]) + str(body["data"])
    assert body["not_included"]["ai_review_packets_and_results"].startswith("not persisted")
    assert owner_records["submission"]["submission_id"] == submissions[0]["submission_id"]


def test_account_deletion_requires_reauthentication_and_removes_only_owner_data():
    from app.api.auth import auth_store

    owner = auth_store.register_user(f"{uuid4().hex}@example.test", PASSWORD, "Delete me")
    foreign = auth_store.register_user(f"{uuid4().hex}@example.test", PASSWORD, "Keep me")
    owner_session = auth_store.create_session(owner["user_id"])
    foreign_session = auth_store.create_session(foreign["user_id"])
    own_records = _seed_private_account_records(owner["user_id"], "owner")
    foreign_records = _seed_private_account_records(foreign["user_id"], "foreign")
    from app.api.features import prediction_ledger_for_owner, _prediction_ledger_path
    prediction_ledger_for_owner(owner["user_id"]).record_forecast(
        forecast_id="delete-forecast-owner",
        canonical_event_id="owner-event", sport="football", market_key="match_result",
        selection_key="home", predicted_at="2026-12-01T10:00:00Z",
        event_start="2026-12-01T18:00:00Z",
        probabilities={"home": 0.6, "draw": 0.2, "away": 0.2},
        model_id="baseline", model_version="1.0",
    )
    owner_ledger_path = _prediction_ledger_path(owner["user_id"])


    session_client = TestClient(app)
    context = {
        "cookies": {
            "fi_session": owner_session["session_token"],
            "fi_csrf": owner_session["csrf_token"],
        }
    }
    assert session_client.request("DELETE", "/api/v1/auth/account", json={
        "password": PASSWORD, "confirmation": "delete"
    }, **context).status_code == 422

    wrong_password = session_client.request("DELETE", "/api/v1/auth/account", json={
        "password": "incorrect password", "confirmation": "DELETE MY ACCOUNT"
    }, **context)
    assert wrong_password.status_code == 403
    assert auth_store.session_for_token(owner_session["session_token"]) is not None
    assert workspace_store.project_owner(own_records["project"]["project_id"]) == owner["user_id"]

    deleted = session_client.request("DELETE", "/api/v1/auth/account", json={
        "password": PASSWORD, "confirmation": "DELETE MY ACCOUNT"
    }, **context)
    assert deleted.status_code == 200, deleted.text
    body = deleted.json()
    assert body["status"] == "account_deleted"
    assert body["deleted_records"]["auth_users"] == 1
    assert body["deleted_records"]["bet_slip_submissions"] == 1
    assert body["deleted_records"]["analyst_projects"] == 1
    assert body["deleted_records"]["analyst_notes"] == 1
    assert body["deleted_records"]["analyst_watchlist"] == 1
    assert body["deleted_records"]["alert_rules"] == 1
    assert body["deleted_records"]["alert_events"] == 1
    assert body["deleted_records"]["risk_entries"] == 1
    assert body["deleted_records"]["prediction_ledger_files"] == 1
    assert not owner_ledger_path.exists()
    assert auth_store.session_for_token(owner_session["session_token"]) is None
    assert auth_store.session_for_token(foreign_session["session_token"]) is not None
    assert workspace_store.project_owner(own_records["project"]["project_id"]) is None
    assert workspace_store.project_owner(foreign_records["project"]["project_id"]) == foreign["user_id"]
    assert submission_store.export_all(owner["user_id"]) == []
    assert submission_store.export_all(foreign["user_id"])[0]["submission_id"] == foreign_records["submission"]["submission_id"]
    assert risk_ledger.export_user_data(owner["user_id"]) == []
    assert len(risk_ledger.export_user_data(foreign["user_id"])) >= 1
    assert alert_store.list_rules(owner["user_id"]) == []
    assert len(alert_store.list_rules(foreign["user_id"])) >= 1
    assert auth_store.authenticate_password(owner["email"], PASSWORD) is None
    assert auth_store.authenticate_password(foreign["email"], PASSWORD) is not None
