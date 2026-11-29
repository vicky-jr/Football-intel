from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app


PASSWORD = "A very strong password with numbers 482!"


def _register(client: TestClient):
    email = f"{uuid4().hex}@example.test"
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": PASSWORD, "display_name": "History Test"},
    )
    assert response.status_code == 200, response.text
    return response.json()["user"]


def test_private_submission_history_round_trip_and_cross_account_isolation():
    first = TestClient(app)
    second = TestClient(app)
    first_user = _register(first)

    created = first.post(
        "/api/v1/bet-slips/submissions/text",
        json={
            "text": "Arsenal vs Chelsea | Match Result | Arsenal | 1.80",
            "mode": "my_selections",
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["source_evidence"]["server_persistence"] == "account_scoped"
    submission_id = body["submission_id"]

    drafts = first.post(
        "/api/v1/bet-slips/submissions/selection-drafts",
        json={
            "extracted_text": body["source_evidence"]["extracted_text"],
            "submission_id": submission_id,
            "mode": "my_selections",
        },
    )
    assert drafts.status_code == 200

    history = first.get("/api/v1/bet-slips/submissions/history")
    assert history.status_code == 200
    assert [item["submission_id"] for item in history.json()["submissions"]] == [submission_id]

    detail = first.get(f"/api/v1/bet-slips/submissions/history/{submission_id}")
    assert detail.status_code == 200
    saved = detail.json()["submission"]
    assert saved["payload"]["source_evidence"]["extracted_text"].startswith("Arsenal vs Chelsea")
    assert saved["review_state"]["draft_count"] == 1
    assert saved["payload"]["source_evidence"]["server_persistence"] == "account_scoped"

    _register(second)
    assert second.get("/api/v1/bet-slips/submissions/history").json()["submissions"] == []
    assert second.get(f"/api/v1/bet-slips/submissions/history/{submission_id}").status_code == 404
    assert second.delete(f"/api/v1/bet-slips/submissions/history/{submission_id}").status_code == 404

    deleted = first.delete(f"/api/v1/bet-slips/submissions/history/{submission_id}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert first.get("/api/v1/bet-slips/submissions/history").json()["submissions"] == []


def test_submission_history_requires_an_authenticated_account():
    guest = TestClient(app)
    response = guest.get("/api/v1/bet-slips/submissions/history")
    assert response.status_code == 401



def test_saved_review_state_can_be_resumed_and_is_owner_scoped():
    first = TestClient(app)
    second = TestClient(app)
    _register(first)
    created = first.post(
        "/api/v1/bet-slips/submissions/text",
        json={
            "text": "Arsenal vs Chelsea | Match Result | Arsenal | 1.80",
            "mode": "my_selections",
        },
    )
    assert created.status_code == 200
    submission_id = created.json()["submission_id"]

    state = {
        "workflow_mode": "my_selections",
        "draft_count": 1,
        "drafts": [{
            "event_description": "Arsenal vs Chelsea",
            "market_description": "Match Result",
            "selection_description": "Arsenal",
            "odds_decimal": 1.80,
            "searchResult": {"candidates": [{"event": {"name": "Arsenal vs Chelsea"}}]},
        }],
        "unresolved_lines": [{"raw_text": "needs clarification"}],
        "slip": [{
            "provider_id": "feed-a",
            "source_event_id": "event-a",
            "source_market_id": "market-a",
            "source_book_id": "book-a",
            "source_selection_id": "selection-a",
            "user_confirmed": True,
        }],
    }
    saved = first.post(
        f"/api/v1/bet-slips/submissions/history/{submission_id}/review-state",
        json=state,
    )
    assert saved.status_code == 200, saved.text
    detail = first.get(f"/api/v1/bet-slips/submissions/history/{submission_id}").json()["submission"]
    assert detail["review_state"]["drafts"][0]["searchResult"]["candidates"][0]["event"]["name"] == "Arsenal vs Chelsea"
    assert detail["review_state"]["slip"][0]["source_event_id"] == "event-a"

    _register(second)
    foreign = second.post(
        f"/api/v1/bet-slips/submissions/history/{submission_id}/review-state",
        json=state,
    )
    assert foreign.status_code == 404


def test_review_state_rejects_wrong_mode_and_unsupported_shapes():
    client = TestClient(app)
    _register(client)
    created = client.post(
        "/api/v1/bet-slips/submissions/text",
        json={"text": "Arsenal win @ 1.80", "mode": "my_selections"},
    )
    submission_id = created.json()["submission_id"]

    wrong_mode = client.post(
        f"/api/v1/bet-slips/submissions/history/{submission_id}/review-state",
        json={"workflow_mode": "improve_selections", "draft_count": 0, "drafts": []},
    )
    assert wrong_mode.status_code == 422

    unsupported = client.post(
        f"/api/v1/bet-slips/submissions/history/{submission_id}/review-state",
        json={"workflow_mode": "my_selections", "draft_count": 0, "drafts": [], "owner_id": "attacker"},
    )
    assert unsupported.status_code == 422



def test_manual_correction_review_state_validates_required_fields_and_decimal_odds():
    client = TestClient(app)
    _register(client)
    created = client.post(
        "/api/v1/bet-slips/submissions/text",
        json={"text": "unstructured selection note", "mode": "my_selections"},
    )
    assert created.status_code == 200
    submission_id = created.json()["submission_id"]
    url = f"/api/v1/bet-slips/submissions/history/{submission_id}/review-state"

    invalid_odds = client.post(url, json={
        "workflow_mode": "my_selections",
        "draft_count": 1,
        "drafts": [{
            "event_description": "Arsenal vs Chelsea",
            "market_description": "Match Result",
            "selection_description": "Arsenal",
            "odds_decimal": 1,
            "manual_correction": True,
        }],
    })
    assert invalid_odds.status_code == 422

    missing_market = client.post(url, json={
        "workflow_mode": "my_selections",
        "draft_count": 1,
        "drafts": [{
            "event_description": "Arsenal vs Chelsea",
            "market_description": "",
            "selection_description": "Arsenal",
            "odds_decimal": 1.8,
            "manual_correction": True,
        }],
    })
    assert missing_market.status_code == 422

    valid = client.post(url, json={
        "workflow_mode": "my_selections",
        "draft_count": 1,
        "drafts": [{
            "draft_id": "manual-1",
            "event_description": "Arsenal vs Chelsea",
            "market_description": "Match Result",
            "selection_description": "Arsenal",
            "odds_decimal": 1.8,
            "period_description": "Full Time",
            "manual_correction": True,
            "searchResult": {},
        }],
        "unresolved_lines": [],
        "slip": [],
    })
    assert valid.status_code == 200, valid.text
    detail = client.get(f"/api/v1/bet-slips/submissions/history/{submission_id}").json()["submission"]
    assert detail["review_state"]["drafts"][0]["manual_correction"] is True
    assert detail["review_state"]["drafts"][0]["odds_decimal"] == 1.8
