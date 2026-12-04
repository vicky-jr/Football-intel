"""FastAPI application for Football Intel."""
import os
from pathlib import Path

from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from fastapi import FastAPI, Query, HTTPException
from app.models import AnalysisRequest, AnalysisResponse
from app.providers.base import ProviderMarket, ProviderSelection
from app.services.analysis import analyze_fixture
from app.services.sqlite_store import SQLiteMarketStore
from app.services.market_movement import summarize_odds_movement
from app.services.market_taxonomy import MarketTaxonomyRegistry
from app.services.data_quality import assess_market_freshness
from app.services.market_data_quality import stored_snapshot_quality
from app.services.settlement_rules import compare_settlement_profiles
from app.api.features import router as feature_router, settlement_rule_registry
from app.api.bookmakers import router as bookmaker_router, configure_market_store
from app.api.auth import router as auth_router, auth_store
from app.api.ai_research import router as ai_research_router
from app.api.model_eligibility import router as model_eligibility_router
from app.security import AUTH_REQUIRED, AuthenticationMiddleware

market_taxonomy = MarketTaxonomyRegistry()
market_store = SQLiteMarketStore(
    os.getenv("FOOTBALL_INTEL_DB_PATH", "data/football_intel.sqlite3")
)
configure_market_store(market_store)

app = FastAPI(
    title="Football Intel API",
    description=(
        "A transparent sports-intelligence foundation. Experimental estimates "
        "use supplied statistics only; provider feeds require separate authorisation."
    ),
    version="0.2.0",
)


app.add_middleware(
    AuthenticationMiddleware,
    auth_store=auth_store,
    auth_required=AUTH_REQUIRED,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    """Serve the service worker at the origin root so it can control /app."""
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


@app.get("/app", include_in_schema=False)
def slip_review_workspace():
    """Serve the browser-based slip review workspace."""
    return FileResponse(STATIC_DIR / "index.html")


app.include_router(auth_router)
app.include_router(ai_research_router)
app.include_router(feature_router)
app.include_router(model_eligibility_router)
app.include_router(bookmaker_router)


@app.get("/")
def root():
    return {
        "name": "Football Intel API",
        "version": app.version,
        "docs": "/docs",
        "app": "/app",
        "authentication": "/api/v1/auth/config",
        "coverage": "/api/v1/coverage",
    }


@app.get("/health")
def health():
    return {"status": "ok", "storage": "sqlite"}


@app.get("/api/v1/settlement-rules")
def settlement_rule_profiles():
    """List bookmaker settlement profiles that have been explicitly registered."""
    profiles = settlement_rule_registry.list_profiles()
    return {
        "profiles": profiles,
        "verified_profile_count": sum(
            item["verification_status"] == "verified" for item in profiles
        ),
        "note": "No bookmaker settlement profile is pre-verified; official rule evidence is required.",
    }


@app.get("/api/v1/settlement-rules/compare")
def compare_settlement_rules(left_profile_id: str, right_profile_id: str):
    """Compare two registered bookmaker settlement profiles."""
    from fastapi import HTTPException
    try:
        left = settlement_rule_registry.get(left_profile_id)
        right = settlement_rule_registry.get(right_profile_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return compare_settlement_profiles(left, right)


@app.get("/api/v1/taxonomy/definitions")
def taxonomy_definitions():
    """List the canonical market vocabulary currently supported."""
    return {
        "taxonomy_version": "1.0",
        "definitions": market_taxonomy.definitions(),
        "provider_mappings_loaded": 0,
        "note": "Only explicitly verified provider mappings may classify source markets.",
    }


@app.get("/api/v1/providers/{provider_id}/events/{source_event_id}/freshness")
def event_market_freshness(
    provider_id: str,
    source_event_id: str,
    max_age_seconds: int = Query(default=300, ge=0, le=86400),
):
    """Assess collection recency separately from provider-source freshness."""
    snapshots = market_store.snapshots_for_event(provider_id, source_event_id, limit=1)
    latest = snapshots[0] if snapshots else None
    quality = (
        stored_snapshot_quality(market_store, latest, source_event_id)
        if latest else {"status": "no_snapshot", "safe_for_downstream_processing": False}
    )
    results = []
    for market in (latest or {}).get("markets", []):
        results.append({
            "source_market_id": market.get("source_market_id"),
            "source_market_name": market.get("name"),
            "freshness": assess_market_freshness(
                market,
                latest["captured_at"],
                max_age_seconds=max_age_seconds,
            ),
        })
    return {
        "provider": provider_id,
        "source_event_id": source_event_id,
        "snapshot_found": latest is not None,
        "quality_audit": quality,
        "markets": results,
    }


@app.get("/api/v1/integrations/sportradar/status")
def sportradar_integration_status():
    """Report local configuration only; this endpoint does not make a paid API call."""
    configured = bool(os.getenv("SPORTRADAR_ODDS_API_KEY"))
    return {
        "provider": "sportradar-prematch",
        "configured": configured,
        "package": "prematch",
        "access_level": os.getenv("SPORTRADAR_ACCESS_LEVEL", "trial"),
        "access_tier": "not_checked",
        "note": "The actual access tier is determined from the X-Origin-Id response header after an authenticated Books request.",
        "next_step": "Configure the server-side API key and run scripts/collect_sportradar_prematch.py" if not configured else "Run the Prematch collection script to verify live access and actual bookmaker coverage.",
    }


@app.get("/api/v1/integrations/status")
def integration_status():
    """Report configured credentials and persisted scan evidence without probing providers.

    This endpoint never makes outbound requests, tests credentials, or exposes
    secret values. A configured key is not proof of provider entitlement or data
    rights; a recorded successful scan is not proof of complete market coverage.
    """
    provider_specs = [
        {
            "provider_id": "oddsrelay-raw-ng",
            "display_name": "OddsRelay Raw Odds",
            "region": "ng",
            "package": "raw",
            "credential_configured": bool(os.getenv("ODDSRELAY_API_KEY")),
            "secret_name": "ODDSRELAY_API_KEY",
            "next_step": (
                "Add ODDSRELAY_API_KEY as a server-side secret, then run the free "
                "account-scope check. Confirm Enterprise/business data-use rights "
                "before using collected data for Football Intel."
            ),
        },
        {
            "provider_id": "sportradar-prematch",
            "display_name": "Sportradar Odds Comparison",
            "region": "not_established",
            "package": "prematch",
            "credential_configured": bool(os.getenv("SPORTRADAR_ODDS_API_KEY")),
            "secret_name": "SPORTRADAR_ODDS_API_KEY",
            "access_level": os.getenv("SPORTRADAR_ACCESS_LEVEL", "trial"),
            "next_step": (
                "Add SPORTRADAR_ODDS_API_KEY as a server-side secret, request the "
                "required package and OC Core entitlement from Sportradar Support, "
                "then run the access check."
            ),
        },
        {
            "provider_id": "the-odds-api-v4",
            "display_name": "The Odds API v4",
            "region": "international_regions_only",
            "package": "featured_current_odds",
            "credential_configured": bool(os.getenv("THE_ODDS_API_KEY")),
            "secret_name": "THE_ODDS_API_KEY",
            "next_step": (
                "Add THE_ODDS_API_KEY as a server-side secret, run the free sports "
                "catalogue check, then explicitly quote the per-run credit estimate. "
                "The public regions do not include Nigeria; only use this as a "
                "supplementary international source."
            ),
        },
    ]

    all_scans = market_store.scan_history(limit=500)
    integrations = []
    for spec in provider_specs:
        provider_id = spec["provider_id"]
        provider_scans = [
            item for item in all_scans if item.get("provider") == provider_id
        ]
        latest = provider_scans[0] if provider_scans else None
        report = (latest or {}).get("report") or {}
        successful_scan = bool(
            latest
            and latest.get("status") == "complete"
            and latest.get("completed_at")
        )
        try:
            health_report = market_store.provider_health_report(
                provider=provider_id
            )
            health = health_report.get("providers", {}).get(provider_id)
        except (AttributeError, KeyError, TypeError, ValueError):
            health = None

        if not spec["credential_configured"]:
            state = "not_configured"
        elif successful_scan:
            state = "scan_recorded_entitlement_and_rights_unverified"
        elif latest and latest.get("status") == "partial":
            state = "last_scan_partial"
        elif latest:
            state = "scan_recorded_no_success"
        else:
            state = "key_configured_not_verified"

        public_spec = {
            key: value for key, value in spec.items()
            if key not in {"secret_name", "credential_configured"}
        }
        integrations.append({
            **public_spec,
            "credential_configured": spec["credential_configured"],
            "status": state,
            "successful_scan_recorded": successful_scan,
            "last_scan": (
                {
                    "status": latest.get("status"),
                    "started_at": latest.get("started_at"),
                    "completed_at": latest.get("completed_at"),
                    "scan_date": latest.get("scan_date"),
                    "package": latest.get("package"),
                    "books_discovered": report.get("books_discovered", 0),
                    "sports_discovered": report.get("sports_discovered", 0),
                    "competitions_discovered": report.get("competitions_discovered", 0),
                    "events_discovered": report.get("events_discovered", 0),
                    "events_scanned": report.get("events_scanned", 0),
                    "markets_received": report.get("markets_received", 0),
                    "selections_received": report.get("selections_received", 0),
                    "failure_count": len(report.get("failures") or []),
                    "coverage_warning_count": len(report.get("coverage_warnings") or []),
                }
                if latest else None
            ),
            "local_scan_health": health,
            "provider_entitlement": "not_verified_by_this_endpoint",
            "commercial_data_rights": "not_verified",
            "complete_market_coverage": "not_established",
            "next_step": spec["next_step"],
        })
    return {
        "integrations": integrations,
        "checks_performed": [
            "server_environment_secret_presence",
            "local_persisted_scan_history",
            "local_scan_health_summary",
        ],
        "external_requests_made": False,
        "provider_credentials_or_secret_values_returned": False,
        "note": (
            "Configuration and local scan history only. This endpoint does not "
            "contact providers, validate credentials, establish entitlement, grant "
            "commercial data rights, or prove complete event/market coverage."
        ),
    }


@app.get("/api/v1/discovery/inventory")
def discovery_inventory(
    provider_id: str | None = None,
    stage: str | None = None,
    limit: int = Query(default=500, ge=1, le=5000),
):
    """Return the raw Books/Sports/Competitions/Stages inventory discovered by provider scans."""
    try:
        return {
            "items": market_store.discovery_inventory(
                provider=provider_id, stage=stage, limit=limit
            )
        }
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/v1/capabilities")
def provider_capabilities(provider_id: str | None = None):
    """Report provider sports, event, package and market capabilities from observations."""
    return market_store.provider_capability_report(provider=provider_id)


@app.get("/api/v1/providers/{provider_id}/capabilities")
def one_provider_capabilities(provider_id: str):
    """Return observed capabilities for one provider; unknown providers return 404."""
    report = market_store.provider_capability_report(provider=provider_id)
    if not report["providers"]:
        raise HTTPException(status_code=404, detail="No observations recorded for this provider")
    return report["providers"][provider_id]


@app.get("/api/v1/providers/health")
def provider_health(
    provider_id: str | None = None,
    stale_after_seconds: int = Query(default=1800, ge=1, le=604800),
):
    """Report provider reliability from persisted scan outcomes, not live probes."""
    try:
        return market_store.provider_health_report(
            provider=provider_id,
            stale_after_seconds=stale_after_seconds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/v1/providers/{provider_id}/health")
def one_provider_health(
    provider_id: str,
    stale_after_seconds: int = Query(default=1800, ge=1, le=604800),
):
    """Return recorded health for one provider; providers without scans return 404."""
    try:
        report = market_store.provider_health_report(
            provider=provider_id,
            stale_after_seconds=stale_after_seconds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not report["providers"]:
        raise HTTPException(status_code=404, detail="No scan history recorded for this provider")
    return report["providers"][provider_id]


@app.get("/api/v1/coverage/bookmakers")
def bookmaker_market_coverage():
    """Return bookmaker/sport/market observations from persisted snapshots."""
    return market_store.bookmaker_market_coverage_report()


@app.get("/api/v1/coverage")
def coverage():
    """Return persisted market-observation coverage by provider."""
    return market_store.coverage_report()


@app.get("/api/v1/scans")
def scans(limit: int = Query(default=50, ge=1, le=500)):
    """Return recent provider scan runs, including partial failures."""
    return {"scans": market_store.scan_history(limit=limit)}


@app.get("/api/v1/providers/{provider_id}/events/{source_event_id}/snapshots")
def event_market_snapshots(
    provider_id: str,
    source_event_id: str,
    limit: int = Query(default=100, ge=1, le=500),
):
    """Return the original market and selection payloads captured for an event."""
    snapshots = market_store.snapshots_for_event(
        provider_id, source_event_id, limit=limit
    )
    # This is a diagnostic/raw-evidence endpoint: preserve the original payload,
    # but attach the persisted audit so callers cannot mistake it for approved data.
    audited_snapshots = []
    for snapshot in snapshots:
        quality = stored_snapshot_quality(
            market_store, snapshot, source_event_id
        )
        audited_snapshots.append({
            **snapshot,
            "quality_audit": quality,
            "safe_for_downstream_processing": (
                quality.get("safe_for_downstream_processing") is True
            ),
        })
    return {
        "provider": provider_id,
        "source_event_id": source_event_id,
        "snapshots": audited_snapshots,
        "data_use": "diagnostic_only_quality_gate_required_before_downstream_use",
    }


@app.get(
    "/api/v1/providers/{provider_id}/events/{source_event_id}/taxonomy"
)
def event_market_taxonomy(
    provider_id: str,
    source_event_id: str,
    limit: int = Query(default=1, ge=1, le=500),
):
    """Show conservative canonical classifications for captured event markets."""
    snapshots = market_store.snapshots_for_event(provider_id, source_event_id, limit=limit)
    latest = snapshots[0] if snapshots else None
    results = []
    for market in (latest or {}).get("markets", []):
        source = {
            "provider": market.get("provider", provider_id),
            "source_event_id": market.get("source_event_id", source_event_id),
            "source_market_id": market.get("source_market_id"),
            "name": market.get("name", ""),
            "period": market.get("period"),
            "line": market.get("line"),
            "status": market.get("status"),
            "selections": [],
        }
        source["selections"] = [
            ProviderSelection(
                item.get("source_selection_id"),
                item.get("name", ""),
                item.get("odds_decimal"),
                item.get("participant"),
                item.get("raw") or {},
            )
            for item in market.get("selections", [])
        ]
        provider_market = ProviderMarket(**source)
        results.append({
            "source_market_id": provider_market.source_market_id,
            "source_market_name": provider_market.name,
            "source_period": provider_market.period,
            "source_line": provider_market.line,
            "classification": market_taxonomy.classify(
                provider_market,
                sport=market_store.event_sport(provider_id, source_event_id),
            ),
        })
    quality = (
        stored_snapshot_quality(market_store, latest, source_event_id)
        if latest else {
            "status": "no_snapshot",
            "safe_for_downstream_processing": False,
        }
    )
    return {
        "provider": provider_id,
        "source_event_id": source_event_id,
        "captured_at": latest.get("captured_at") if latest else None,
        "quality_audit": quality,
        "safe_for_downstream_processing": (
            quality.get("safe_for_downstream_processing") is True
        ),
        "classification_scope": (
            "diagnostic_taxonomy_only_not_a_verified_provider_market_mapping"
        ),
        "markets": results,
    }


@app.get(
    "/api/v1/providers/{provider_id}/events/{source_event_id}/markets/"
    "{source_market_id}/selections/{source_selection_id}/movement"
)
def selection_movement(
    provider_id: str,
    source_event_id: str,
    source_market_id: str,
    source_selection_id: str,
    limit: int = Query(default=500, ge=1, le=2000),
    book_id: str | None = Query(default=None),
):
    """Summarize observed decimal-odds movement for one provider-native selection."""
    try:
        snapshots = market_store.snapshots_for_event(provider_id, source_event_id, limit=limit)
        quality_checks = [
            stored_snapshot_quality(market_store, snapshot, source_event_id)
            for snapshot in snapshots
        ]
        blocked = [item for item in quality_checks if item.get("safe_for_downstream_processing") is not True]
        if blocked:
            return {
                "status": "blocked_market_data_quality",
                "provider": provider_id,
                "source_event_id": source_event_id,
                "observations": [],
                "movement": None,
                "quality_block_count": len(blocked),
                "next_step": "Run a provider scan and use only snapshots with a recorded structural quality pass.",
            }
        history = market_store.selection_price_history(
            provider_id, source_event_id, source_market_id, source_selection_id,
            limit, source_book_id=book_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "status": "available",
        "provider": provider_id,
        "source_event_id": source_event_id,
        "source_market_id": source_market_id,
        "source_selection_id": source_selection_id,
        "source_book_id": book_id,
        "observations": history,
        "movement": summarize_odds_movement(history),
    }


@app.post("/api/v1/analyze", response_model=AnalysisResponse)
def analyze(request: AnalysisRequest):
    """Analyze a fixture from user-supplied team statistics."""
    return analyze_fixture(request)
