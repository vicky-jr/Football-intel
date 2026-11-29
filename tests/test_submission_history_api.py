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
