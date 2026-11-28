import hashlib

import pytest

from app.services.bet_slip_submission import (
    create_submission_envelope,
    create_text_submission,
)


def test_text_submission_preserves_original_note_and_fingerprints_it():
    source = "Arsenal win @ 1.80\nChelsea vs Spurs - unsure"
    result = create_text_submission(
        source,
        mode="my_selections",
        destination_bookmaker_id="operator-demo",
        stake=100,
    )
    assert result["status"] == "intake_complete"
    assert result["workflow_mode"] == "my_selections"
    assert result["source_evidence"]["sha256"] == hashlib.sha256(source.encode()).hexdigest()
    assert result["source_evidence"]["extracted_text"] == source
    assert result["bookmaker_context"]["destination_bookmaker_id"] == "operator-demo"
    assert result["interpretation"]["selection_count"] == 1
    assert result["interpretation"]["status"] == "partially_parsed_requires_review"
    assert result["downstream_actions"]["booking_code_generation"] == "not_available"


def test_ai_prediction_mode_does_not_claim_to_predict():
    result = create_text_submission("Arsenal vs Chelsea, tonight", mode="ai_predictions")
    assert result["workflow_mode"] == "ai_predictions"
    assert result["downstream_actions"]["prediction_or_selection_review"] == "not_run"
    assert result["interpretation"]["status"] == "needs_interpretation_or_clarification"


def test_improve_selections_mode_keeps_original_selection_without_modifying_it():
    result = create_text_submission("Over 2.5 goals @ 1.90", mode="improve_selections")
    assert result["workflow_mode"] == "improve_selections"
    assert result["reconstruction"]["selections"][0]["selection"] == "Over 2.5 goals"
    assert result["downstream_actions"]["prediction_or_selection_review"] == "not_run"


@pytest.mark.parametrize("mode", ["unknown", "", None])
def test_unknown_workflow_mode_is_rejected(mode):
    with pytest.raises(ValueError):
        create_text_submission("A selection", mode=mode)


def test_image_envelope_requires_valid_source_fingerprint_and_media_type():
    with pytest.raises(ValueError):
        create_submission_envelope(
            mode="my_selections",
            source_type="image",
            source_sha256="invalid",
            extracted_text="",
            parsed_result={"selections": [], "unparsed_lines": []},
            media_type="image/png",
        )
    with pytest.raises(ValueError):
        create_submission_envelope(
            mode="my_selections",
            source_type="image",
            source_sha256="a" * 64,
            extracted_text="",
            parsed_result={"selections": [], "unparsed_lines": []},
            media_type="image/svg+xml",
        )
