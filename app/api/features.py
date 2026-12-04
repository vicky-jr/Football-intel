"""API routes for the extended sports-intelligence feature foundations.

These endpoints expose deterministic research services. Production deployment
must add authentication, authorisation, rate limits and user-data protections.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Header

from app.services.alerts import evaluate_price_alert
from app.services.alert_store import AlertStore
from app.services.settlement_rules import SettlementRuleProfile, compare_settlement_profiles
from app.services.settlement_store import PersistentSettlementRuleRegistry
from app.services.analyst_workspace import AnalystWorkspaceStore
from app.services.backtesting import chronological_split, compare_model_forecasts, compare_forecasts_to_market_baseline, evaluate_forecasts
from app.services.bet_slip import reconstruct_bet_slip
from app.services.bet_slip_submission import create_submission_envelope, create_text_submission
from app.services.bet_slip_submission_store import BetSlipSubmissionStore
from app.services.selection_drafts import parse_selection_drafts, resolve_confirmed_native_selections
from app.services.fixture_discovery import search_stored_fixture_candidates
from app.services.selection_review import (
    confirm_stored_market_selection,
    confirm_stored_market_selections,
    preview_stored_market_selection,
)
from app.services.booking_code_adapters import BookingCodeAdapterRegistry
from app.services.booking_code_conversion import convert_booking_code
from app.services.manage_bet_codes import ManageBetCodesClient, ManageBetCodesError
from app.services.bet_slip_portability import plan_bookmaker_portability
from app.services.portability_mappings import PortabilityMappingRegistry
from app.services.stored_portability import build_verified_stored_destination_offers
from app.services.sqlite_store import SQLiteMarketStore
from app.api.bookmakers import bookmaker_directory
from app.services.ocr import TesseractBetSlipOCR
from app.services.bookmaker_intelligence import summarize_bookmaker_behaviour
from app.services.confidence import assess_evidence_confidence
from app.services.market_data_quality import audit_market_batch, stored_snapshot_quality
from app.services.event_matching import match_events
from app.services.game_lab import analyse_game_rounds, verify_seed_commitment
from app.services.historical_results import HistoricalResultsStore
from app.services.odds_comparison import compare_bookmaker_odds
from app.services.market_value import assess_market_value
from app.services.responsible_gambling import RiskLimits, evaluate_risk
from app.services.risk_ledger import RiskLedger
from app.services.specialists import aggregate_specialist_assessments
from app.services.temporal_model_registry import TemporalModelRegistry
from app.services.feature_snapshot_eligibility import assess_feature_snapshot_eligibility
from app.services.prediction_ledger import PredictionLedger
from app.security import AUTH_REQUIRED

DB_PATH = os.getenv("FOOTBALL_INTEL_DB_PATH", "data/football_intel.sqlite3")
workspace_store = AnalystWorkspaceStore(DB_PATH)
results_store = HistoricalResultsStore(DB_PATH)
risk_ledger = RiskLedger(DB_PATH)
alert_store = AlertStore(DB_PATH)
settlement_rule_registry = PersistentSettlementRuleRegistry(DB_PATH)
portability_mapping_registry = PortabilityMappingRegistry(DB_PATH)
booking_code_adapter_registry = BookingCodeAdapterRegistry()
market_snapshot_store = SQLiteMarketStore(DB_PATH)
temporal_model_registry = TemporalModelRegistry(DB_PATH)
submission_store = BetSlipSubmissionStore(
    DB_PATH,
    retention_days=int(os.getenv("FOOTBALL_INTEL_SUBMISSION_RETENTION_DAYS", "90")),
    max_per_account=int(os.getenv("FOOTBALL_INTEL_SUBMISSION_MAX_PER_ACCOUNT", "200")),
)

router = APIRouter(prefix="/api/v1", tags=["extended-intelligence"])


def _bad_request(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))



def _prediction_ledger_path(owner_id: str) -> Path:
    """Return a stable, non-guessable per-account ledger path."""
    if DB_PATH == ":memory:":
        raise RuntimeError("account-scoped prediction ledger requires persistent database storage")
    owner = owner_id.strip()
    if not owner:
        raise ValueError("authenticated owner is required")
    digest = hashlib.sha256(owner.encode("utf-8")).hexdigest()
    database = Path(DB_PATH).expanduser()
    directory = database.parent / f"{database.stem}_prediction_ledgers"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{digest}.sqlite3"


def prediction_ledger_for_owner(owner_id: str) -> PredictionLedger:
    """Open only the prediction ledger belonging to the authenticated account."""
    return PredictionLedger(_prediction_ledger_path(owner_id))


def delete_prediction_ledger_for_owner(owner_id: str) -> bool:
    """Delete an account's isolated ledger after the account owner is re-authenticated."""
    path = _prediction_ledger_path(owner_id)
    existed = path.exists()
    for candidate in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        candidate.unlink(missing_ok=True)
    return existed


def _quality_passed_market_snapshots(snapshots: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Only pass snapshots whose originating scan contains a structural quality pass."""
    accepted = []
    excluded = 0
    for snapshot in snapshots:
        quality = stored_snapshot_quality(
            market_snapshot_store,
            snapshot,
            str(snapshot.get("source_event_id") or ""),
        )
        if quality.get("safe_for_downstream_processing") is True:
            accepted.append(snapshot)
        else:
            excluded += 1
    return accepted, excluded


def _require_submission_owner(request: Request) -> str:
    """Submission history is available only to an authenticated account."""
    user = getattr(request.state, "user", None)
    if not isinstance(user, dict) or not user.get("user_id"):
        raise HTTPException(status_code=401, detail="authentication_required")
    return str(user["user_id"])


def _persist_submission_if_authenticated(request: Request, envelope: dict[str, Any]) -> dict[str, Any]:
    """Persist a source envelope only under the server-authenticated account identity."""
    user = getattr(request.state, "user", None)
    source = envelope.get("source_evidence")
    if not isinstance(source, dict):
        raise ValueError("submission source evidence is missing")
    if not isinstance(user, dict) or not user.get("user_id"):
        source["server_persistence"] = "not_saved_authentication_required"
        return envelope
    record = submission_store.create(str(user["user_id"]), envelope)
    source["server_persistence"] = "account_scoped"
    source["retention_expires_at"] = record["expires_at"]
    source["retention_days"] = submission_store.retention_days
    return envelope


def _owner_from_request(request: Request, supplied_owner_id: str | None = None) -> str:
    """Authenticated account identity always overrides caller-supplied owner identifiers."""
    user = getattr(request.state, "user", None)
    if isinstance(user, dict) and user.get("user_id"):
        return str(user["user_id"])
    if AUTH_REQUIRED:
        raise HTTPException(status_code=401, detail="authentication_required")
    if not isinstance(supplied_owner_id, str) or not supplied_owner_id.strip():
        raise _bad_request(ValueError("owner_id is required in local development mode"))
    return supplied_owner_id.strip()


def _assert_project_access(request: Request, project_id: str) -> None:
    user = getattr(request.state, "user", None)
    if not isinstance(user, dict):
        if AUTH_REQUIRED:
            raise HTTPException(status_code=401, detail="authentication_required")
        return
    owner_id = workspace_store.project_owner(project_id)
    if owner_id is None or owner_id != user.get("user_id"):
        # Use 404 for both absent and foreign projects to avoid ownership disclosure.
        raise HTTPException(status_code=404, detail="project not found")


def _assert_alert_access(request: Request, rule_id: str) -> None:
    user = getattr(request.state, "user", None)
    if not isinstance(user, dict):
        if AUTH_REQUIRED:
            raise HTTPException(status_code=401, detail="authentication_required")
        return
    try:
        rule = alert_store.get_rule(rule_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="alert rule not found") from exc
    if rule.get("owner_id") != user.get("user_id"):
        raise HTTPException(status_code=404, detail="alert rule not found")


@router.get("/features")
def feature_catalogue():
    return {
        "implemented_foundations": [
            "cross-provider event candidate matching",
            "historical results with provenance and correction history",
            "decimal odds comparison, implied probabilities and overround",
            "chronological backtesting, calibration metrics and paired de-vigged bookmaker market-baseline evaluation",
            "persisted threshold alert rules, cooldowns and alert history",
            "optional Tesseract screenshot OCR and OCR-text bet-slip reconstruction",
            "mode-aware text/image submission intake with source fingerprints and conservative interpretation envelopes",
            "account-scoped submission history with automatic expiry, per-account caps, and individual or bulk deletion",
            "explicit-format selection draft parsing and all-or-nothing confirmed native-leg resolution",
            "ranked fixture and market candidate discovery from locally persisted provider snapshots",
            "latest-snapshot bookmaker/market/selection review and explicit confirmation through verified mappings",
            "all-or-nothing latest-snapshot recheck and verified mapping resolution for multi-leg slips",
            "bookmaker-specific booking-code decoder/encoder contract with verification-gated capability registry",
            "optional consent-gated Manage Bet Codes third-party booking-code conversion client",
            "canonical bet-slip portability planning with event, market, settlement and freshness gates",
            "stored destination-offer discovery using verified bookmaker, event, market and selection mappings",
            "persistent versioned settlement-rule profiles",
            "responsible-gambling exposure checks and user-entered risk ledger",
            "proprietary-game descriptive research and seed commitment check",
            "specialist evidence aggregation interface",
            "opt-in AI research council with local Ollama, free-only OpenRouter, operator-confirmed Gemini free tier, and manually supplied external reviews",
            "observable bookmaker behaviour summaries",
            "evidence confidence and abstention gate",
            "unified event analysis report combining point-in-time factor coverage and evidence-gated market value review",
            "deterministic provider market-batch structural quality audit integrated into ingestion scan history",
            "account-isolated append-only prediction ledger with verified-outcome-only evaluation reports",
            "analyst projects, notes and watchlists",
        ],
        "integration_gaps": [
            "complete the endpoint-wide quality-gate coverage audit for any new market consumers; persisted quality-pass gates currently protect fixture discovery, selection review, odds-history and stored destination-offer workflows",
            "verified live bookmaker feeds and official result sources",
            "host-installed Tesseract runtime, OCR language tuning and consent workflow",
            "visual fixture understanding, validated AI prediction and selection-improvement execution from user images or notes",
            "authenticated manual correction/replacement controls and destination-offer review UI",
            "deployed sport/market prediction models with prospective validation",
            "training, inference, calibration monitoring and controlled model promotion",
            "automated authorised official-results ingestion and adjudication for verified outcome recording",
            "notification delivery and persisted alert preferences",
            "user authentication and tenant isolation",
            "native bookmaker-specific booking-code decoders/encoders and independent validation; third-party provider integration requires an API key and explicit per-request consent",
        ],
    }


@router.post("/data-quality/market-batch")
def audit_provider_market_batch(payload: dict[str, Any]):
    """Audit a supplied provider batch; this does not verify source truth or coverage."""
    try:
        markets = payload["markets"]
        if not isinstance(markets, list) or len(markets) > 500:
            raise ValueError("markets must be a list with at most 500 entries")
        return audit_market_batch(
            provider_id=payload["provider_id"],
            event=payload["event"],
            markets=markets,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/events/match")
def cross_provider_event_match(payload: dict[str, Any]):
    try:
        return match_events(
            payload["left"],
            payload["right"],
            auto_match_threshold=float(payload.get("auto_match_threshold", 0.92)),
            review_threshold=float(payload.get("review_threshold", 0.72)),
            kickoff_tolerance_minutes=int(payload.get("kickoff_tolerance_minutes", 180)),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/odds/compare")
def odds_comparison(payload: dict[str, Any]):
    try:
        return compare_bookmaker_odds(payload.get("quotes", []))
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.post("/analysis/market-value")
def market_value_analysis(payload: dict[str, Any]):
    """Evaluate supplied calibrated probabilities against a verified bookmaker quote."""
    try:
        return assess_market_value(
            model_probability=payload["model_probability"],
            probability_lower=payload["probability_lower"],
            probability_upper=payload["probability_upper"],
            decimal_odds=payload["decimal_odds"],
            model_calibrated=payload.get("model_calibrated") is True,
            market_mapping_verified=payload.get("market_mapping_verified") is True,
            settlement_verified=payload.get("settlement_verified") is True,
            bookmaker_availability_verified=payload.get("bookmaker_availability_verified") is True,
            quote_freshness=payload.get("quote_freshness", "unknown"),
            minimum_expected_value=payload.get("minimum_expected_value", 0.0),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


def _require_model_registry_operator(token: str | None) -> None:
    """Fail closed: model metadata writes are restricted to an operator secret."""
    expected = os.getenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="model_registry_operator_token_not_configured")
    if not token or not secrets.compare_digest(token, expected):
        raise HTTPException(status_code=403, detail="model_registry_operator_access_required")


@router.post("/models/feature-snapshots")
def create_point_in_time_feature_snapshot(
    payload: dict[str, Any],
    x_model_registry_token: str | None = Header(default=None),
):
    _require_model_registry_operator(x_model_registry_token)
    try:
        return temporal_model_registry.create_feature_snapshot(payload)
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("/models/feature-snapshots")
def list_point_in_time_feature_snapshots(
    entity_type: str | None = None,
    entity_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    x_model_registry_token: str | None = Header(default=None),
):
    _require_model_registry_operator(x_model_registry_token)
    try:
        return {"snapshots": temporal_model_registry.list_feature_snapshots(
            entity_type=entity_type, entity_id=entity_id, limit=limit
        )}
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("/models/feature-snapshots/{snapshot_id}")
def get_point_in_time_feature_snapshot(
    snapshot_id: str,
    x_model_registry_token: str | None = Header(default=None),
):
    _require_model_registry_operator(x_model_registry_token)
    try:
        return temporal_model_registry.get_feature_snapshot(snapshot_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="feature snapshot not found") from exc


@router.post("/models/feature-snapshots/{snapshot_id}/eligibility")
def assess_stored_feature_snapshot_eligibility(
    snapshot_id: str,
    payload: dict[str, Any],
    x_model_registry_token: str | None = Header(default=None),
):
    """Run a fail-closed training-input screen on an immutable stored snapshot."""
    _require_model_registry_operator(x_model_registry_token)
    try:
        snapshot = temporal_model_registry.get_feature_snapshot(snapshot_id)
        return assess_feature_snapshot_eligibility(
            snapshot,
            required_schema_version=payload["required_schema_version"],
            training_started_at=payload["training_started_at"],
            max_source_age_seconds=int(payload.get("max_source_age_seconds", 86400)),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="feature snapshot not found") from exc
    except (TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/models/registry")
def register_model_version(
    payload: dict[str, Any],
    x_model_registry_token: str | None = Header(default=None),
):
    _require_model_registry_operator(x_model_registry_token)
    try:
        return temporal_model_registry.register_model_version(payload)
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("/models/registry")
def list_registered_model_versions(
    sport: str | None = None,
    market_family: str | None = None,
    task: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    x_model_registry_token: str | None = Header(default=None),
):
    _require_model_registry_operator(x_model_registry_token)
    try:
        return {"models": temporal_model_registry.list_model_versions(
            sport=sport, market_family=market_family, task=task, limit=limit
        )}
    except ValueError as exc:
        raise _bad_request(exc) from exc



@router.post("/analysis/recorded-baseline")
def create_recorded_baseline_forecasts(payload: dict[str, Any], request: Request):
    """Run the experimental Poisson baseline and append its outputs to this account's ledger.

    Recording is opt-in and requires an explicit canonical event identity and
    event start. The baseline is not calibrated and is never presented as a
    validated betting model.
    """
    from app.models import AnalysisRequest
    from app.services.analysis import analyze_fixture

    owner = _owner_from_request(request, payload.get("owner_id"))
    try:
        canonical_event_id = payload["canonical_event_id"]
        sport = payload.get("sport", "football")
        competition = payload.get("competition")
        event_start = payload["event_start"]
        request_payload = AnalysisRequest(**payload["analysis"])
        result = analyze_fixture(request_payload)
        by_market = {item.market: item for item in result.markets}
        one_x_two = [item for item in result.markets if item.market == "1X2"]
        goals = by_market["Goals"]
        btts = by_market["Both teams to score"]
        # The 0-8 score grid is truncated. Renormalise the 1X2 outcomes before
        # persistence so the ledger receives a valid probability distribution.
        raw_1x2 = {
            "home": one_x_two[0].probability,
            "draw": one_x_two[1].probability,
            "away": one_x_two[2].probability,
        }
        total = sum(raw_1x2.values())
        if total <= 0:
            raise ValueError("baseline produced an invalid 1X2 probability distribution")
        probabilities = {
            key: value / total for key, value in raw_1x2.items()
        }
        odds = payload.get("offered_odds") or {}
        if not isinstance(odds, dict):
            raise ValueError("offered_odds must be an object keyed by market")
        now = datetime.now(timezone.utc).isoformat()
        common = {
            "canonical_event_id": canonical_event_id,
            "sport": sport,
            "competition": competition,
            "predicted_at": now,
            "event_start": event_start,
            "model_id": "poisson-baseline-experimental",
            "model_version": "0.2.0",
            "evidence": [{
                "kind": "user_supplied_team_statistics",
                "home_team": result.home_team,
                "away_team": result.away_team,
                "home_stats": request_payload.home.dict(),
                "away_stats": request_payload.away.dict(),
                "home_advantage": request_payload.home_advantage,
                "limitations": result.limitations,
            }],
            "source_refs": [],
        }
        forecasts = []
        market_records = [
            {
                "market_key": "three_way_result",
                "selection_key": "full_time_result",
                "probabilities": probabilities,
                "offered_odds": odds.get("three_way_result"),
            },
            {
                "market_key": "total_goals_2_5",
                "selection_key": "over_2_5",
                "probabilities": {"over": goals.probability, "under": 1.0 - goals.probability},
                "offered_odds": odds.get("total_goals_2_5"),
            },
            {
                "market_key": "both_teams_to_score",
                "selection_key": "yes",
                "probabilities": {"yes": btts.probability, "no": 1.0 - btts.probability},
                "offered_odds": odds.get("both_teams_to_score"),
            },
        ]
        ledger = prediction_ledger_for_owner(owner)
        for item in market_records:
            forecasts.append(ledger.record_forecast(**common, **item))
        return {
            "status": "recorded_experimental_baseline",
            "forecast_count": len(forecasts),
            "forecasts": forecasts,
            "analysis": result.dict(),
            "model_notice": (
                "Experimental Poisson baseline using only supplied team averages. "
                "It is not calibrated, independently validated, or a betting recommendation."
            ),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/models/predictions")
def create_account_prediction(payload: dict[str, Any], request: Request):
    """Persist a forecast inside the authenticated account's isolated ledger."""
    owner_id = _owner_from_request(request, payload.get("owner_id"))
    allowed = {
        "forecast_id", "canonical_event_id", "sport", "competition", "market_key",
        "selection_key", "predicted_at", "event_start", "probabilities", "offered_odds",
        "model_id", "model_version", "feature_snapshot_id", "evidence", "source_refs",
    }
    values = {key: value for key, value in payload.items() if key in allowed}
    try:
        return prediction_ledger_for_owner(owner_id).record_forecast(**values)
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.get("/models/predictions")
def list_account_predictions(
    request: Request,
    owner_id: str | None = None,
    canonical_event_id: str | None = None,
    model_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
):
    owner = _owner_from_request(request, owner_id)
    try:
        return {"forecasts": prediction_ledger_for_owner(owner).list_forecasts(
            canonical_event_id=canonical_event_id, model_id=model_id, limit=limit, offset=offset
        )}
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("/models/predictions/evaluable")
def list_account_evaluable_predictions(
    request: Request,
    owner_id: str | None = None,
    model_id: str | None = None,
    limit: int = Query(default=1000, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
):
    owner = _owner_from_request(request, owner_id)
    try:
        return {"forecasts": prediction_ledger_for_owner(owner).list_evaluable_forecasts(
            model_id=model_id, limit=limit, offset=offset
        )}
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("/models/predictions/evaluation")
def evaluate_account_prediction_ledger(
    request: Request,
    owner_id: str | None = None,
    model_id: str | None = None,
    limit: int = Query(default=1000, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    calibration_bins: int = Query(default=10, ge=1, le=50),
):
    """Evaluate only independently verified outcomes from this account's ledger.

    Results describe the requested page, not the entire ledger when pagination
    is used. Provisional, disputed and unrecorded outcomes are reported but
    never included in scoring.
    """
    owner = _owner_from_request(request, owner_id)
    try:
        ledger = prediction_ledger_for_owner(owner)
        records = ledger.list_forecasts(model_id=model_id, limit=limit, offset=offset)
        evaluable = [
            item for item in records
            if item.get("outcome_status") == "verified"
            and isinstance(item.get("effective_outcome"), dict)
        ]
        excluded = {
            "provisional": sum(item.get("outcome_status") == "provisional" for item in records),
            "disputed": sum(item.get("outcome_status") == "disputed" for item in records),
            "unrecorded": sum(item.get("outcome_status") == "unrecorded" for item in records),
        }
        if not evaluable:
            return {
                "status": "insufficient_data",
                "sample_size": 0,
                "class_order": [],
                "metrics": None,
                "excluded_outcomes": excluded,
                "records_in_page": len(records),
                "limit": limit,
                "offset": offset,
                "evaluation_policy": "verified, non-disputed outcomes only; page-scoped descriptive metrics",
            "interpretation_note": "Small samples are descriptive only and do not establish predictive skill, calibration quality or profitability.",
            }

        class_order = list(evaluable[0]["probabilities"])
        expected_classes = set(class_order)
        if len(class_order) < 2 or any(
            not isinstance(item.get("probabilities"), dict)
            or set(item["probabilities"]) != expected_classes
            for item in evaluable
        ):
            raise ValueError("evaluated forecasts must use the same probability outcome classes")
        rows = [
            {
                "predicted_at": item["predicted_at"],
                "event_start": item["event_start"],
                "probabilities": item["probabilities"],
                "outcome": item["effective_outcome"]["outcome"],
            }
            for item in evaluable
        ]
        metrics = evaluate_forecasts(
            rows, class_order=class_order, calibration_bins=calibration_bins
        )
        return {
            "status": metrics["status"],
            "sample_size": metrics["sample_size"],
            "class_order": class_order,
            "metrics": metrics,
            "excluded_outcomes": excluded,
            "records_in_page": len(records),
            "limit": limit,
            "offset": offset,
            "evaluation_policy": "verified, non-disputed outcomes only; page-scoped descriptive metrics",
        }
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("/models/predictions/{forecast_id}")
def get_account_prediction(forecast_id: str, request: Request, owner_id: str | None = None):
    owner = _owner_from_request(request, owner_id)
    try:
        return prediction_ledger_for_owner(owner).get_forecast(forecast_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="forecast not found") from exc


@router.post("/models/predictions/{forecast_id}/outcomes")
def append_account_prediction_outcome(
    forecast_id: str, payload: dict[str, Any], request: Request, owner_id: str | None = None
):
    """Append a user-supplied outcome as unverified evidence; clients cannot self-verify."""
    owner = _owner_from_request(request, owner_id)
    try:
        return prediction_ledger_for_owner(owner).record_outcome(
            forecast_id=forecast_id,
            outcome=payload["outcome"],
            observed_at=payload["observed_at"],
            source_name=payload["source_name"],
            source_url=payload.get("source_url"),
            supersedes_outcome_id=payload.get("supersedes_outcome_id"),
            correction_reason=payload.get("correction_reason"),
            verified=False,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/models/predictions/{forecast_id}/verified-outcomes")
def append_operator_verified_prediction_outcome(
    forecast_id: str,
    payload: dict[str, Any],
    request: Request,
    owner_id: str | None = None,
    x_model_registry_token: str | None = Header(default=None),
):
    """Append a verified result only after operator and source-governance checks."""
    _require_model_registry_operator(x_model_registry_token)

    # A token alone is not evidence that a source is authoritative. Operators
    # must explicitly configure the exact source names approved for adjudication.
    allowed_sources = {
        item.strip().casefold()
        for item in os.getenv("FOOTBALL_INTEL_VERIFIED_RESULT_SOURCES", "").split(",")
        if item.strip()
    }
    if not allowed_sources:
        raise HTTPException(status_code=503, detail="verified_result_sources_not_configured")

    source_name = payload.get("source_name")
    if not isinstance(source_name, str) or source_name.strip().casefold() not in allowed_sources:
        raise _bad_request(ValueError("source_name is not in the verified-result source allowlist"))

    source_url = payload.get("source_url")
    if not isinstance(source_url, str) or not source_url.strip():
        raise _bad_request(ValueError("source_url is required for verified result adjudication"))
    from urllib.parse import urlparse
    parsed_source_url = urlparse(source_url.strip())
    if parsed_source_url.scheme != "https" or not parsed_source_url.hostname or parsed_source_url.username or parsed_source_url.password:
        raise _bad_request(ValueError("source_url must be an absolute HTTPS URL without embedded credentials"))

    # Bind each approved source identity to exact HTTPS hostnames. A source-name
    # allowlist alone could otherwise be paired with an unrelated or attacker URL.
    try:
        configured_hosts = json.loads(os.getenv("FOOTBALL_INTEL_VERIFIED_RESULT_SOURCE_HOSTS", "{}"))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=503, detail="verified_result_source_hosts_invalid") from exc
    if not isinstance(configured_hosts, dict) or not configured_hosts:
        raise HTTPException(status_code=503, detail="verified_result_source_hosts_not_configured")
    approved_hosts = configured_hosts.get(source_name.strip(), configured_hosts.get(source_name.strip().casefold()))
    if not isinstance(approved_hosts, list) or not approved_hosts or any(
        not isinstance(host, str) or not host.strip() or "/" in host or ":" in host
        for host in approved_hosts
    ):
        raise HTTPException(status_code=503, detail="verified_result_source_hosts_not_configured")
    if parsed_source_url.hostname.casefold() not in {host.strip().casefold() for host in approved_hosts}:
        raise _bad_request(ValueError("source_url host is not approved for this verified-result source"))

    verification_note = payload.get("verification_note")
    if not isinstance(verification_note, str) or len(verification_note.strip()) < 20:
        raise _bad_request(ValueError("verification_note must document the verification basis (at least 20 characters)"))

    owner = _owner_from_request(request, owner_id or payload.get("owner_id"))
    try:
        return prediction_ledger_for_owner(owner).record_outcome(
            forecast_id=forecast_id,
            outcome=payload["outcome"],
            observed_at=payload["observed_at"],
            source_name=source_name.strip(),
            source_url=source_url.strip(),
            supersedes_outcome_id=payload.get("supersedes_outcome_id"),
            correction_reason=payload.get("correction_reason"),
            verification_note=verification_note.strip(),
            verified=True,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/models/backtest")
def model_backtest(payload: dict[str, Any]):
    try:
        forecasts = payload.get("forecasts", [])
        result = evaluate_forecasts(
            forecasts,
            class_order=payload["class_order"],
            calibration_bins=int(payload.get("calibration_bins", 10)),
        )
        if payload.get("cutoff"):
            result["chronological_split"] = {
                key: len(value)
                for key, value in chronological_split(forecasts, payload["cutoff"]).items()
            }
        return result
    except (KeyError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/models/compare")
def model_comparison(
    payload: dict[str, Any],
    x_model_registry_token: str | None = Header(default=None),
):
    """Compare supplied forecast snapshots on their common verified sample.

    The endpoint is stateless: it does not read or expose another account's
    stored predictions. Callers must supply outcome_verified=true only when
    they have independently verified the result.
    """
    _require_model_registry_operator(x_model_registry_token)
    try:
        return compare_model_forecasts(
            payload.get("forecasts", []),
            class_order=payload["class_order"],
            minimum_common_events=int(payload.get("minimum_common_events", 5)),
            calibration_bins=int(payload.get("calibration_bins", 10)),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/models/market-baseline")
def market_baseline_comparison(
    payload: dict[str, Any],
    x_model_registry_token: str | None = Header(default=None),
):
    """Compare model probabilities with complete contemporaneous bookmaker prices."""
    _require_model_registry_operator(x_model_registry_token)
    try:
        return compare_forecasts_to_market_baseline(
            payload.get("forecasts", []),
            class_order=payload["class_order"],
            minimum_common_events=int(payload.get("minimum_common_events", 30)),
            calibration_bins=int(payload.get("calibration_bins", 10)),
            max_odds_age_seconds=int(payload.get("max_odds_age_seconds", 900)),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/alerts/rules")
def create_market_alert_rule(payload: dict[str, Any], request: Request):
    try:
        return alert_store.create_rule(
            owner_id=_owner_from_request(request, payload.get("owner_id")),
            provider_id=payload["provider_id"],
            comparable_market_key=payload["comparable_market_key"],
            threshold_percent=float(payload.get("threshold_percent", 5.0)),
            cooldown_seconds=int(payload.get("cooldown_seconds", 900)),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.get("/alerts/rules")
def list_market_alert_rules(request: Request, owner_id: str | None = None):
    return {"rules": alert_store.list_rules(_owner_from_request(request, owner_id))}


@router.post("/alerts/rules/{rule_id}/enabled")
def set_market_alert_rule_enabled(rule_id: str, payload: dict[str, Any], request: Request):
    try:
        _assert_alert_access(request, rule_id)
        enabled = payload["enabled"]
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be a boolean")
        alert_store.set_enabled(rule_id, enabled)
        return {"rule_id": rule_id, "enabled": enabled}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/alerts/rules/{rule_id}/evaluate")
def evaluate_persisted_alert_rule(rule_id: str, payload: dict[str, Any], request: Request):
    try:
        _assert_alert_access(request, rule_id)
        rule = alert_store.get_rule(rule_id)
        if payload.get("provider_id") not in (None, rule["provider_id"]):
            raise ValueError("provider_id does not match the saved alert rule")
        if payload.get("comparable_market_key") not in (None, rule["comparable_market_key"]):
            raise ValueError("comparable_market_key does not match the saved alert rule")
        evaluation = evaluate_price_alert(
            payload.get("history", []),
            threshold_percent=rule["threshold_percent"],
            minimum_observations=int(payload.get("minimum_observations", 2)),
            rule_id=rule_id,
        )
        persisted = None
        if evaluation.get("triggered"):
            persisted = alert_store.record_trigger(
                rule_id,
                str(payload.get("dedupe_key", rule["comparable_market_key"])),
                evaluation["latest_observed_at"],
                evaluation,
            )
        return {"evaluation": evaluation, "persistence": persisted}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.get("/alerts/events")
def list_market_alert_events(request: Request, owner_id: str | None = None, limit: int = 100):
    try:
        return {"events": alert_store.list_events(_owner_from_request(request, owner_id), limit)}
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.post("/alerts/price-movement")
def market_price_alert(payload: dict[str, Any]):
    try:
        return evaluate_price_alert(
            payload.get("history", []),
            threshold_percent=float(payload.get("threshold_percent", 5.0)),
            minimum_observations=int(payload.get("minimum_observations", 2)),
            rule_id=str(payload.get("rule_id", "default")),
        )
    except (TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/bet-slips/ocr")
async def bet_slip_ocr(request: Request, stake: float | None = Query(default=None, gt=0)):
    """OCR a screenshot in memory; no image bytes are retained by this endpoint."""
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in {"image/png", "image/jpeg", "image/webp"}:
        raise HTTPException(status_code=415, detail="send a PNG, JPEG or WebP image")
    image_bytes = await request.body()
    try:
        return TesseractBetSlipOCR().extract_and_reconstruct(image_bytes, stake=stake)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.post("/bet-slips/reconstruct")
def bet_slip_reconstruction(payload: dict[str, Any]):
    try:
        return reconstruct_bet_slip(
            payload["extracted_text"],
            image_sha256=payload.get("image_sha256"),
            stake=float(payload["stake"]) if payload.get("stake") is not None else None,
        )
    except (KeyError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc






@router.post("/bet-slips/convert-via-third-party")
def convert_booking_code_via_third_party(
    payload: dict[str, Any],
    access_token: str | None = Header(default=None, alias="X-Integration-Access-Token"),
):
    """Use Manage Bet Codes only after internal access and per-request data consent.

    This submits the source code to a third party. It does not place a bet.
    """
    if os.getenv("FOOTBALL_INTEL_ENABLE_MANAGE_BET_CODES", "false").strip().casefold() != "true":
        raise HTTPException(status_code=503, detail="Third-party booking-code conversion is disabled.")
    expected_token = os.getenv("FOOTBALL_INTEL_MANAGE_BET_CODES_ACCESS_TOKEN", "")
    if not expected_token or not access_token or not secrets.compare_digest(access_token, expected_token):
        raise HTTPException(status_code=401, detail="Valid integration access token required.")
    if payload.get("allow_third_party_processing") is not True:
        raise _bad_request(ValueError("Explicit allow_third_party_processing consent is required."))
    api_key = os.getenv("MANAGE_BET_CODES_API_KEY", "")
    if not api_key:
        raise HTTPException(status_code=503, detail="Manage Bet Codes API key is not configured.")
    try:
        client = ManageBetCodesClient(api_key)
        result = client.convert(
            source_code=payload["source_code"],
            source_bookmaker=payload["source_bookmaker"],
            destination_bookmaker=payload["destination_bookmaker"],
        )
        result["third_party_processing"] = {
            "provider": "Manage Bet Codes",
            "user_consent_recorded_for_this_request": True,
            "source_code_sent_to_provider": True,
            "provider_retention_notice": "The provider states that booking codes and slips are processed for conversion and that conversion history is retained according to the account plan.",
            "pricing_notice": "The provider documents a charge of 2 API credits per successful target conversion.",
        }
        return result
    except ManageBetCodesError as exc:
        detail = {"code": exc.code}
        if exc.http_status is not None:
            detail["provider_http_status"] = exc.http_status
        raise HTTPException(status_code=502, detail=detail) from None
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/bet-slips/convert-booking-code")
def convert_bookmaker_booking_code(payload: dict[str, Any]):
    """Convert a source code only when reviewed adapters and every identity/offer gate pass.

    This route is disabled unless explicitly enabled by an operator behind authenticated
    access control, authorisation, quotas and privacy protections.
    """
    if os.getenv("FOOTBALL_INTEL_ENABLE_BOOKING_CODE_CONVERSION", "false").strip().casefold() != "true":
        raise HTTPException(
            status_code=503,
            detail="Booking-code conversion is disabled. Enable it only behind authenticated and authorised access controls.",
        )
    try:
        source_operator_id = payload["source_operator_id"]
        destination_operator_id = payload["destination_operator_id"]
        max_age_seconds = payload.get("max_age_seconds", 900)
        snapshot_limit = payload.get("snapshot_limit", 5000)
        if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, int):
            raise ValueError("max_age_seconds must be an integer")
        if not 30 <= max_age_seconds <= 86400:
            raise ValueError("max_age_seconds must be between 30 and 86400")
        if isinstance(snapshot_limit, bool) or not isinstance(snapshot_limit, int):
            raise ValueError("snapshot_limit must be an integer")
        if not 1 <= snapshot_limit <= 20000:
            raise ValueError("snapshot_limit must be between 1 and 20000")

        def load_destination_offers(canonical_legs):
            links = bookmaker_directory.list_source_links(destination_operator_id)
            verified_links = [
                item for item in links
                if item.get("verification_status") == "verified"
            ]
            providers = sorted({
                str(item["provider_id"]).strip().casefold()
                for item in verified_links if item.get("provider_id")
            })
            snapshots = (
                market_snapshot_store.recent_snapshots(providers, limit=snapshot_limit)
                if providers else []
            )
            snapshots, quality_excluded = _quality_passed_market_snapshots(snapshots)
            result = build_verified_stored_destination_offers(
                source_bookmaker_id=source_operator_id,
                destination_bookmaker_id=destination_operator_id,
                source_legs=canonical_legs,
                snapshots=snapshots,
                verified_source_links=verified_links,
                verified_mappings=portability_mapping_registry.list_mappings(
                    verification_status="verified", limit=5000
                ),
                settlement_profiles=settlement_rule_registry.list_profiles(),
                max_age_seconds=max_age_seconds,
            )
            result["quality_excluded_snapshot_count"] = quality_excluded
            return result

        result = convert_booking_code(
            source_operator_id=source_operator_id,
            destination_operator_id=destination_operator_id,
            source_booking_code=payload["source_booking_code"],
            adapter_registry=booking_code_adapter_registry,
            mapping_registry=portability_mapping_registry,
            destination_offer_loader=load_destination_offers,
            stake=payload.get("stake"),
        )
        result["snapshot_limit"] = snapshot_limit
        result["freshness_threshold_seconds"] = max_age_seconds
        return result
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.get("/bet-slips/booking-code-adapters")
def list_booking_code_adapters():
    """Report internally registered, reviewed bookmaker-specific code capabilities."""
    return booking_code_adapter_registry.summary()


@router.post("/bet-slips/booking-code-adapters/conversion-readiness")
def booking_code_conversion_readiness(payload: dict[str, Any]):
    """Check decoder/encoder prerequisites without accepting or exposing a booking code."""
    try:
        return booking_code_adapter_registry.conversion_readiness(
            source_operator_id=payload["source_operator_id"],
            destination_operator_id=payload["destination_operator_id"],
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/bet-slips/submissions/text")
def bet_slip_text_submission(payload: dict[str, Any], request: Request):
    """Create and, when signed in, privately retain a written-note submission."""
    try:
        envelope = create_text_submission(
            payload["text"],
            mode=payload["mode"],
            source_bookmaker_id=payload.get("source_bookmaker_id"),
            destination_bookmaker_id=payload.get("destination_bookmaker_id"),
            stake=float(payload["stake"]) if payload.get("stake") is not None else None,
        )
        return _persist_submission_if_authenticated(request, envelope)
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.get("/bet-slips/submissions/history")
def list_bet_slip_submission_history(
    request: Request,
    limit: int = Query(default=30, ge=1, le=100),
):
    """List only the signed-in account's unexpired submission summaries."""
    owner_id = _require_submission_owner(request)
    try:
        submissions = submission_store.list_submissions(owner_id, limit=limit)
    except ValueError as exc:
        raise _bad_request(exc) from exc
    return {
        "submissions": submissions,
        "retention_days": submission_store.retention_days,
        "max_saved_per_account": submission_store.max_per_account,
    }


@router.get("/bet-slips/submissions/history/{submission_id}")
def get_bet_slip_submission_history_item(submission_id: str, request: Request):
    """Return one submission only when it belongs to the signed-in account."""
    owner_id = _require_submission_owner(request)
    submission = submission_store.get_submission(owner_id, submission_id)
    if submission is None:
        raise HTTPException(status_code=404, detail="submission not found")
    return {"submission": submission}


@router.delete("/bet-slips/submissions/history/{submission_id}")
def delete_bet_slip_submission_history_item(submission_id: str, request: Request):
    """Delete one submission owned by the signed-in account."""
    owner_id = _require_submission_owner(request)
    if not submission_store.delete_submission(owner_id, submission_id):
        raise HTTPException(status_code=404, detail="submission not found")
    return {"deleted": True, "submission_id": submission_id}


@router.delete("/bet-slips/submissions/history")
def delete_all_bet_slip_submission_history(request: Request):
    """Delete all submission history owned by the signed-in account."""
    owner_id = _require_submission_owner(request)
    return {"deleted_count": submission_store.delete_all(owner_id)}


@router.post("/bet-slips/submissions/history/{submission_id}/review-state")
def save_bet_slip_submission_review_state(
    submission_id: str,
    payload: dict[str, Any],
    request: Request,
):
    """Save resumable draft/search/slip state for the owning account."""
    owner_id = _require_submission_owner(request)
    submission = submission_store.get_submission(owner_id, submission_id)
    if submission is None:
        raise HTTPException(status_code=404, detail="submission not found")

    allowed = {
        "workflow_mode", "draft_count", "drafts", "unresolved_lines",
        "slip", "last_resolution",
    }
    if set(payload) - allowed:
        raise _bad_request(ValueError("review state contains unsupported fields"))
    if payload.get("workflow_mode") != submission["workflow_mode"]:
        raise _bad_request(ValueError("review workflow mode does not match the saved submission"))

    for field in ("drafts", "unresolved_lines", "slip"):
        value = payload.get(field, [])
        if not isinstance(value, list) or len(value) > 100:
            raise _bad_request(ValueError(f"{field} must be a list with at most 100 items"))
        if field in {"drafts", "slip"} and not all(isinstance(item, dict) for item in value):
            raise _bad_request(ValueError(f"{field} items must be objects"))
    drafts = payload.get("drafts", [])
    for index, draft in enumerate(drafts):
        for field in ("event_description", "market_description", "selection_description"):
            value = draft.get(field)
            if not isinstance(value, str) or not value.strip() or len(value.strip()) > 300:
                raise _bad_request(ValueError(f"drafts[{index}].{field} must be 1 to 300 characters"))
        odds = draft.get("odds_decimal")
        if isinstance(odds, bool):
            raise _bad_request(ValueError(f"drafts[{index}].odds_decimal must be a finite decimal greater than 1"))
        try:
            numeric_odds = float(odds)
        except (TypeError, ValueError):
            raise _bad_request(ValueError(f"drafts[{index}].odds_decimal must be a finite decimal greater than 1"))
        if not math.isfinite(numeric_odds) or not 1 < numeric_odds <= 100000:
            raise _bad_request(ValueError(f"drafts[{index}].odds_decimal must be greater than 1 and no higher than 100000"))
        period = draft.get("period_description")
        if period is not None and (not isinstance(period, str) or len(period) > 100):
            raise _bad_request(ValueError(f"drafts[{index}].period_description must be at most 100 characters"))
        if "searchResult" in draft and not isinstance(draft["searchResult"], dict):
            raise _bad_request(ValueError(f"drafts[{index}].searchResult must be an object"))
        if "manual_correction" in draft and not isinstance(draft["manual_correction"], bool):
            raise _bad_request(ValueError(f"drafts[{index}].manual_correction must be boolean"))

    draft_count = payload.get("draft_count", len(drafts))
    if isinstance(draft_count, bool) or not isinstance(draft_count, int) or draft_count != len(drafts):
        raise _bad_request(ValueError("draft_count must match the saved drafts"))
    if "last_resolution" in payload and not isinstance(payload["last_resolution"], dict):
        raise _bad_request(ValueError("last_resolution must be an object"))

    state = {
        "workflow_mode": payload["workflow_mode"],
        "draft_count": draft_count,
        "drafts": payload.get("drafts", []),
        "unresolved_lines": payload.get("unresolved_lines", []),
        "slip": payload.get("slip", []),
        "last_resolution": payload.get("last_resolution"),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        saved = submission_store.set_review_state(owner_id, submission_id, state)
    except ValueError as exc:
        raise _bad_request(exc) from exc
    if not saved:
        raise HTTPException(status_code=404, detail="submission not found")
    return {"saved": True, "submission_id": submission_id, "updated_at": state["updated_at"]}


@router.post("/bet-slips/submissions/image")
async def bet_slip_image_submission(
    request: Request,
    mode: str = Query(...),
    source_bookmaker_id: str | None = Query(default=None),
    destination_bookmaker_id: str | None = Query(default=None),
    stake: float | None = Query(default=None, gt=0),
):
    """OCR an image and wrap its fingerprint and interpretation in a selected workflow mode."""
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type not in {"image/png", "image/jpeg", "image/webp"}:
        raise HTTPException(status_code=415, detail="send a PNG, JPEG or WebP image")
    image_bytes = await request.body()
    try:
        parsed = TesseractBetSlipOCR().extract_and_reconstruct(image_bytes, stake=stake)
        image_format = str(parsed.get("image_metadata", {}).get("format", "")).upper()
        expected_media_type = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}.get(image_format)
        if expected_media_type != media_type:
            raise ValueError("declared content type does not match the decoded image format")
        extracted_text = parsed.get("extracted_text", "")
        envelope = create_submission_envelope(
            mode=mode,
            source_type="image",
            source_sha256=parsed.get("image_sha256"),
            extracted_text=extracted_text,
            parsed_result=parsed,
            media_type=media_type,
            source_bookmaker_id=source_bookmaker_id,
            destination_bookmaker_id=destination_bookmaker_id,
        )
        return _persist_submission_if_authenticated(request, envelope)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc




@router.post("/bet-slips/fixtures/search")
def search_bet_slip_fixtures(payload: dict[str, Any]):
    """Search provider events with persisted market snapshots for user review."""
    try:
        return search_stored_fixture_candidates(
            store=market_snapshot_store,
            event_description=payload["event_description"],
            sport=payload.get("sport"),
            competition=payload.get("competition"),
            start_time=payload.get("start_time"),
            providers=payload.get("providers"),
            limit=int(payload.get("limit", 10)),
            minimum_score=float(payload.get("minimum_score", 0.35)),
            max_snapshot_age_seconds=int(payload.get("max_snapshot_age_seconds", 900)),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/bet-slips/fixtures/review-selection")
def review_stored_fixture_selection(payload: dict[str, Any]):
    """Preview one exact stored bookmaker market/selection; no confirmation or mapping write."""
    try:
        return preview_stored_market_selection(
            store=market_snapshot_store,
            provider_id=payload["provider_id"],
            source_event_id=payload["source_event_id"],
            source_market_id=payload["source_market_id"],
            source_selection_id=payload["source_selection_id"],
            source_book_id=payload.get("source_book_id"),
            max_snapshot_age_seconds=payload.get("max_snapshot_age_seconds", 900),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/bet-slips/fixtures/confirm-selection")
def confirm_stored_fixture_selection(payload: dict[str, Any]):
    """Recheck and resolve one exact fresh selection after explicit user confirmation."""
    try:
        return confirm_stored_market_selection(
            store=market_snapshot_store,
            mapping_registry=portability_mapping_registry,
            provider_id=payload["provider_id"],
            source_event_id=payload["source_event_id"],
            source_market_id=payload["source_market_id"],
            source_selection_id=payload["source_selection_id"],
            source_book_id=payload["source_book_id"],
            user_confirmed=payload.get("user_confirmed", False),
            max_snapshot_age_seconds=payload.get("max_snapshot_age_seconds", 900),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/bet-slips/fixtures/confirm-selections")
def confirm_stored_fixture_selections(payload: dict[str, Any]):
    """Recheck every slip leg and resolve the complete slip atomically."""
    try:
        return confirm_stored_market_selections(
            store=market_snapshot_store,
            mapping_registry=portability_mapping_registry,
            selections=payload["selections"],
            max_snapshot_age_seconds=payload.get("max_snapshot_age_seconds", 900),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/bet-slips/submissions/selection-drafts")
def bet_slip_selection_drafts(payload: dict[str, Any], request: Request):
    """Create reviewable drafts and attach them to an owned saved submission."""
    try:
        result = parse_selection_drafts(payload["extracted_text"])
        submission_id = payload.get("submission_id")
        result["source_submission_id"] = submission_id
        result["workflow_mode"] = payload.get("mode", "my_selections")
        if result["workflow_mode"] not in {"my_selections", "improve_selections"}:
            raise ValueError("mode must be my_selections or improve_selections")
        user = getattr(request.state, "user", None)
        if submission_id and isinstance(user, dict) and user.get("user_id"):
            owner_id = str(user["user_id"])
            if submission_store.get_submission(owner_id, str(submission_id)) is None:
                raise HTTPException(status_code=404, detail="submission not found")
            submission_store.set_review_state(
                owner_id,
                str(submission_id),
                {
                    "draft_count": result["draft_count"],
                    "drafts": result["drafts"],
                    "unresolved_lines": result["unresolved_lines"],
                    "workflow_mode": result["workflow_mode"],
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
            )
        return result
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/bet-slips/selections/resolve-confirmed")
def resolve_confirmed_bet_slip_selections(payload: dict[str, Any]):
    """Resolve explicit user-confirmed provider IDs through verified mappings only."""
    try:
        return resolve_confirmed_native_selections(
            payload["selections"],
            mapping_registry=portability_mapping_registry,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.get("/bet-slips/mappings")
def list_bet_slip_portability_mappings(
    scope: str | None = Query(default=None),
    provider_id: str | None = Query(default=None),
    verification_status: str | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=5000),
):
    """List canonical event/market/selection mappings; review writes stay internal."""
    try:
        return {
            "mappings": portability_mapping_registry.list_mappings(
                scope=scope, provider_id=provider_id,
                verification_status=verification_status, limit=limit,
            ),
            "summary": portability_mapping_registry.summary(),
        }
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("/bet-slips/mappings/summary")
def bet_slip_portability_mapping_summary():
    return portability_mapping_registry.summary()


@router.post("/bet-slips/resolve-native-leg")
def resolve_native_bet_slip_leg(payload: dict[str, Any]):
    """Resolve one provider-native leg using verified mappings only."""
    try:
        return portability_mapping_registry.resolve_native_leg(
            provider_id=payload["provider_id"],
            source_event_id=payload["source_event_id"],
            source_market_id=payload["source_market_id"],
            source_selection_id=payload["source_selection_id"],
            sport=payload["sport"],
            source_period=payload["source_period"],
            line=payload.get("line"),
            selection_name=payload.get("selection_name"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/bet-slips/portability-check")
def bet_slip_portability_check(payload: dict[str, Any]):
    """Plan canonical leg portability; does not decode or generate bookmaker codes."""
    try:
        return plan_bookmaker_portability(
            source_bookmaker_id=payload["source_bookmaker_id"],
            destination_bookmaker_id=payload["destination_bookmaker_id"],
            source_legs=payload["source_legs"],
            destination_offers=payload.get("destination_offers", []),
            stake=payload.get("stake"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/bet-slips/portability-check-stored")
def bet_slip_portability_check_stored(payload: dict[str, Any]):
    """Match canonical source legs against verified destination bookmaker observations."""
    try:
        source_bookmaker_id = payload["source_bookmaker_id"]
        destination_bookmaker_id = payload["destination_bookmaker_id"]
        source_legs = payload["source_legs"]
        if not isinstance(source_bookmaker_id, str) or not source_bookmaker_id.strip():
            raise ValueError("source_bookmaker_id is required")
        if not isinstance(destination_bookmaker_id, str) or not destination_bookmaker_id.strip():
            raise ValueError("destination_bookmaker_id is required")
        max_age_seconds = payload.get("max_age_seconds", 900)
        snapshot_limit = payload.get("snapshot_limit", 5000)
        if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, int):
            raise ValueError("max_age_seconds must be an integer")
        if isinstance(snapshot_limit, bool) or not isinstance(snapshot_limit, int):
            raise ValueError("snapshot_limit must be an integer")
        if not 1 <= snapshot_limit <= 20000:
            raise ValueError("snapshot_limit must be between 1 and 20000")

        source_links = bookmaker_directory.list_source_links(destination_bookmaker_id)
        verified_links = [
            item for item in source_links
            if item.get("verification_status") == "verified"
        ]
        providers = sorted({
            str(item["provider_id"]).strip().casefold()
            for item in verified_links
            if item.get("provider_id")
        })
        snapshots = (
            market_snapshot_store.recent_snapshots(providers, limit=snapshot_limit)
            if providers else []
        )
        snapshots, quality_excluded = _quality_passed_market_snapshots(snapshots)
        collected = build_verified_stored_destination_offers(
            source_bookmaker_id=source_bookmaker_id,
            destination_bookmaker_id=destination_bookmaker_id,
            source_legs=source_legs,
            snapshots=snapshots,
            verified_source_links=verified_links,
            verified_mappings=portability_mapping_registry.list_mappings(
                verification_status="verified", limit=5000
            ),
            settlement_profiles=settlement_rule_registry.list_profiles(),
            max_age_seconds=max_age_seconds,
        )
        result = plan_bookmaker_portability(
            source_bookmaker_id=source_bookmaker_id,
            destination_bookmaker_id=destination_bookmaker_id,
            source_legs=source_legs,
            destination_offers=collected["offers"],
            stake=payload.get("stake"),
        )
        result["data_source"] = collected["data_source"]
        result["stored_observation_counts"] = collected["counts"]
        result["quality_excluded_snapshot_count"] = quality_excluded
        result["snapshot_limit"] = snapshot_limit
        result["freshness_threshold_seconds"] = max_age_seconds
        result["verification_note"] = (
            collected["note"] + " Source legs must already be decoded and resolved "
            "to canonical identities. This endpoint does not decode or generate "
            "bookmaker booking codes, access accounts or place bets."
        )
        return result
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/risk/check")
def responsible_gambling_check(payload: dict[str, Any]):
    try:
        limits = RiskLimits(**payload["limits"])
        return evaluate_risk(
            proposed_stake=float(payload["proposed_stake"]),
            limits=limits,
            stakes_today=float(payload.get("stakes_today", 0)),
            open_exposure=float(payload.get("open_exposure", 0)),
            net_loss_today=float(payload.get("net_loss_today", 0)),
            self_excluded=bool(payload.get("self_excluded", False)),
            cooling_off_active=bool(payload.get("cooling_off_active", False)),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/risk/records")
def record_risk_entry(payload: dict[str, Any], request: Request):
    try:
        return risk_ledger.record(
            user_id=_owner_from_request(request, payload.get("user_id")),
            occurred_at=payload["occurred_at"],
            stake=float(payload["stake"]),
            status=payload["status"],
            net_result=float(payload["net_result"]) if payload.get("net_result") is not None else None,
            metadata=payload.get("metadata") or {},
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.get("/risk/{user_id}/summary")
def risk_summary(user_id: str, since: str, request: Request):
    return risk_ledger.summary(_owner_from_request(request, user_id), since)


@router.post("/games/analyse")
def proprietary_game_analysis(payload: dict[str, Any]):
    try:
        return analyse_game_rounds(payload["game_spec"], payload.get("rounds", []))
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/games/seed-commitment/verify")
def verify_game_seed(payload: dict[str, Any]):
    try:
        return verify_seed_commitment(payload["server_seed"], payload["published_commitment"])
    except (KeyError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/intelligence/specialists/aggregate")
def specialist_aggregation(payload: dict[str, Any]):
    try:
        return aggregate_specialist_assessments(
            payload.get("assessments", []),
            minimum_independent_specialists=int(payload.get("minimum_independent_specialists", 2)),
        )
    except (TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/intelligence/confidence")
def evidence_confidence(payload: dict[str, Any]):
    try:
        return assess_evidence_confidence(
            source_freshness=payload["source_freshness"],
            verified_market_mapping=bool(payload["verified_market_mapping"]),
            verified_settlement_rules=bool(payload["verified_settlement_rules"]),
            sample_size=int(payload["sample_size"]),
            required_sample_size=int(payload["required_sample_size"]),
            calibrated_model=bool(payload["calibrated_model"]),
            material_disagreement=bool(payload.get("material_disagreement", False)),
            minimum_score=float(payload.get("minimum_score", 0.70)),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/bookmakers/behaviour")
def bookmaker_behaviour(payload: dict[str, Any]):
    try:
        return summarize_bookmaker_behaviour(
            payload.get("observations", []),
            minimum_market_series=int(payload.get("minimum_market_series", 5)),
            follow_on_window_minutes=int(payload.get("follow_on_window_minutes", 30)),
        )
    except (TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/results")
def record_historical_result(payload: dict[str, Any]):
    try:
        # Client-submitted records are never marked verified by this public API.
        return results_store.record_result(
            canonical_event_id=payload["canonical_event_id"],
            sport=payload["sport"],
            outcome=payload["outcome"],
            result_payload=payload.get("result_payload") or {},
            source_name=payload["source_name"],
            source_url=payload.get("source_url"),
            observed_at=payload["observed_at"],
            verified=False,
            supersedes_result_id=payload.get("supersedes_result_id"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.post("/settlement-rules/register")
def register_settlement_rule(payload: dict[str, Any]):
    """Store a submitted rule profile as unverified; an authorised review is still required."""
    try:
        profile_data = dict(payload)
        profile_data["verification_status"] = "unverified"
        profile_data["verified_at"] = None
        profile = SettlementRuleProfile(**profile_data)
        settlement_rule_registry.register(profile)
        return {"stored": True, "profile_id": profile.profile_id,
                "verification_status": "unverified",
                "note": "The submitted source has not been independently reviewed."}
    except (TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.get("/settlement-rules/persisted")
def list_persisted_settlement_rules():
    profiles = settlement_rule_registry.list_profiles()
    return {"profiles": profiles,
            "verified_profile_count": sum(x["verification_status"] == "verified" for x in profiles)}


@router.get("/settlement-rules/persisted/compare")
def compare_persisted_settlement_rules(left_profile_id: str, right_profile_id: str):
    try:
        return compare_settlement_profiles(
            settlement_rule_registry.get(left_profile_id),
            settlement_rule_registry.get(right_profile_id),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/results/{canonical_event_id}")
def historical_event_results(canonical_event_id: str):
    return {"results": results_store.get_event_results(canonical_event_id)}


@router.post("/workspaces/projects")
def create_analyst_project(payload: dict[str, Any], request: Request):
    try:
        return workspace_store.create_project(
            _owner_from_request(request, payload.get("owner_id")),
            payload["name"], payload.get("description", "")
        )
    except (KeyError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.get("/workspaces/projects")
def list_analyst_projects(request: Request, owner_id: str | None = None):
    return {"projects": workspace_store.list_projects(_owner_from_request(request, owner_id))}


@router.post("/workspaces/projects/{project_id}/notes")
def add_analyst_note(project_id: str, payload: dict[str, Any], request: Request):
    try:
        _assert_project_access(request, project_id)
        return workspace_store.add_note(
            project_id, payload["title"], payload["body"], payload.get("evidence_ids", [])
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (KeyError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc


@router.get("/workspaces/projects/{project_id}/notes")
def list_analyst_notes(project_id: str, request: Request):
    _assert_project_access(request, project_id)
    return {"notes": workspace_store.list_notes(project_id)}


@router.post("/workspaces/projects/{project_id}/watchlist")
def add_analyst_watchlist_item(project_id: str, payload: dict[str, Any], request: Request):
    try:
        _assert_project_access(request, project_id)
        return workspace_store.add_watchlist_item(
            project_id, payload["item_key"], payload["item_type"], payload["label"]
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("/workspaces/projects/{project_id}/watchlist")
def list_analyst_watchlist(project_id: str, request: Request):
    _assert_project_access(request, project_id)
    return {"items": workspace_store.list_watchlist(project_id)}


from app.services.event_analysis import build_event_analysis_report


@router.post("/analysis/event-report")
def event_analysis_report(payload: dict[str, Any]):
    """Combine point-in-time context coverage with optional evidence-gated value review."""
    try:
        return build_event_analysis_report(
            sport=payload["sport"],
            as_of=payload["as_of"],
            event_start=payload["event_start"],
            observations=payload.get("observations", []),
            market_assessment=payload.get("market_assessment"),
            additional_domains=payload.get("additional_domains", []),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise _bad_request(ValueError(str(exc))) from exc
