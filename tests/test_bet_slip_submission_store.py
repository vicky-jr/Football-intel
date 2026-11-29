from datetime import datetime, timedelta, timezone

import pytest

from app.services.bet_slip_submission_store import BetSlipSubmissionStore


def envelope(submission_id: str, *, mode: str = "my_selections", source_type: str = "text"):
    return {
        "submission_id": submission_id,
        "workflow_mode": mode,
        "source_evidence": {
            "source_type": source_type,
            "sha256": "a" * 64,
            "extracted_text": "Arsenal | Match Result | Arsenal | 1.80",
            "server_persistence": "not_enabled",
        },
        "interpretation": {"selection_count": 1, "selections": [{}]},
        "reconstruction": {"selections": [{}]},
    }


def test_submission_history_is_private_and_supports_detail_and_deletion(tmp_path):
    store = BetSlipSubmissionStore(tmp_path / "submissions.sqlite3")
    created = store.create("account-one", envelope("submission-1"))

    assert created["submission_id"] == "submission-1"
    assert store.list_submissions("account-one")[0]["submission_id"] == "submission-1"
    assert store.list_submissions("account-two") == []

    detail = store.get_submission("account-one", "submission-1")
    assert detail is not None
    assert detail["payload"]["source_evidence"]["server_persistence"] == "account_scoped"
    assert detail["payload"]["source_evidence"]["retention_days"] == 90
    assert store.get_submission("account-two", "submission-1") is None

    assert store.delete_submission("account-two", "submission-1") is False
    assert store.get_submission("account-one", "submission-1") is not None
    assert store.delete_submission("account-one", "submission-1") is True
    assert store.get_submission("account-one", "submission-1") is None


def test_retention_expiry_and_per_account_cap_are_enforced(tmp_path):
    store = BetSlipSubmissionStore(
        tmp_path / "submissions.sqlite3",
        retention_days=2,
        max_per_account=2,
    )
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store.create("account-one", envelope("old"), now=start)
    store.create("account-one", envelope("middle"), now=start + timedelta(hours=1))
    store.create("account-one", envelope("new"), now=start + timedelta(hours=2))

    remaining = store.list_submissions("account-one", now=start + timedelta(hours=3))
    assert {item["submission_id"] for item in remaining} == {"middle", "new"}

    expired = store.list_submissions("account-one", now=start + timedelta(days=3))
    assert expired == []


def test_bulk_delete_is_limited_to_the_owning_account(tmp_path):
    store = BetSlipSubmissionStore(tmp_path / "submissions.sqlite3")
    store.create("account-one", envelope("one"))
    store.create("account-one", envelope("two"))
    store.create("account-two", envelope("three"))

    assert store.delete_all("account-one") == 2
    assert store.list_submissions("account-one") == []
    assert [row["submission_id"] for row in store.list_submissions("account-two")] == ["three"]


def test_store_rejects_raw_image_payloads_and_invalid_retention_config(tmp_path):
    store = BetSlipSubmissionStore(tmp_path / "submissions.sqlite3")
    payload = envelope("image-submission", source_type="image")
    payload["image_bytes"] = b"not-retained"
    with pytest.raises(ValueError, match="image bytes"):
        store.create("account-one", payload)

    with pytest.raises(ValueError):
        BetSlipSubmissionStore(tmp_path / "invalid.sqlite3", retention_days=0)



def test_review_state_payload_is_bounded(tmp_path):
    store = BetSlipSubmissionStore(tmp_path / "submissions.sqlite3")
    store.create("account-one", envelope("submission-1"))
    with pytest.raises(ValueError, match="1 MB"):
        store.set_review_state(
            "account-one",
            "submission-1",
            {"notes": "x" * 1_000_001},
        )
