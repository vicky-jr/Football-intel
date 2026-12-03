from uuid import uuid4
from fastapi.testclient import TestClient
from app.main import app

client=TestClient(app)

def test_feature_catalogue_exposes_the_requested_foundations():
 r=client.get("/api/v1/features")
 assert r.status_code==200
 assert "cross-provider event candidate matching" in r.json()["implemented_foundations"]
 assert "host-installed Tesseract runtime, OCR language tuning and consent workflow" in r.json()["integration_gaps"]

def test_event_matching_and_odds_comparison_api():
 left={"provider":"a","source_event_id":"1","sport":"football","competition":"league",
       "home":"Arsenal","away":"Chelsea","start_time":"2026-12-01T18:00:00+00:00"}
 right={**left,"provider":"b","source_event_id":"2"}
 assert client.post("/api/v1/events/match",json={"left":left,"right":right}).json()["status"]=="matched"
 quotes=[{"bookmaker":"a","selection_key":"home","odds_decimal":2.0,
          "canonical_market_id":"market-v1","settlement_comparable":True,"freshness":"fresh"}]
 result=client.post("/api/v1/odds/compare",json={"quotes":quotes})
 assert result.status_code==200 and result.json()["status"]=="comparable"

def test_risk_and_game_lab_api():
 limits={"max_single_stake":100,"max_daily_stakes":300,"max_open_exposure":200,"max_daily_net_loss":150}
 risk=client.post("/api/v1/risk/check",json={"proposed_stake":50,"limits":limits})
 assert risk.status_code==200 and risk.json()["decision"]=="within_configured_limits"
 game=client.post("/api/v1/games/analyse",json={"game_spec":{"game_id":"demo","rules_version":"v1"},
     "rounds":[{"stake":10,"payout":20,"outcome":"win"}]})
 assert game.status_code==200 and game.json()["next_round_prediction"] is None

def test_persisted_alert_rule_and_workspace_api():
 owner="api-test-"+str(uuid4())
 rule=client.post("/api/v1/alerts/rules",json={"owner_id":owner,"provider_id":"book-a",
     "comparable_market_key":"event-1:market-1","threshold_percent":4,"cooldown_seconds":60})
 assert rule.status_code==200
 assert client.get("/api/v1/alerts/rules",params={"owner_id":owner}).json()["rules"]
 project=client.post("/api/v1/workspaces/projects",json={"owner_id":owner,"name":"API test"})
 assert project.status_code==200
 note=client.post(f"/api/v1/workspaces/projects/{project.json()['project_id']}/notes",
     json={"title":"Evidence","body":"Review source","evidence_ids":["source-1"]})
 assert note.status_code==200

def test_alert_rule_can_be_disabled_and_mismatched_scope_is_rejected():
 owner="alert-api-"+str(uuid4())
 rule=client.post("/api/v1/alerts/rules",json={"owner_id":owner,"provider_id":"book-a",
      "comparable_market_key":"event-a:market-a","threshold_percent":2}).json()
 mismatch=client.post(f"/api/v1/alerts/rules/{rule['rule_id']}/evaluate",json={
      "provider_id":"book-b","history":[]})
 assert mismatch.status_code==422
 disabled=client.post(f"/api/v1/alerts/rules/{rule['rule_id']}/enabled",json={"enabled":False})
 assert disabled.status_code==200 and disabled.json()["enabled"] is False


def test_provider_capability_api_exposes_observation_based_scope(monkeypatch):
 from app import main as main_module

 class FakeStore:
  def provider_capability_report(self, provider=None):
   if provider == "known-feed":
    return {"provider_filter": provider, "provider_count": 1, "providers": {
     "known-feed": {"provider_id": "known-feed", "scope_assessment": {
      "regional_availability": "not_established",
      "proprietary_game_coverage": "not_observed",
     }},
    }}
   return {"provider_filter": provider, "provider_count": 0, "providers": {}}

 monkeypatch.setattr(main_module, "market_store", FakeStore())
 all_sources = client.get("/api/v1/capabilities")
 assert all_sources.status_code == 200
 one_source = client.get("/api/v1/providers/known-feed/capabilities")
 assert one_source.status_code == 200
 assert one_source.json()["scope_assessment"]["regional_availability"] == "not_established"
 missing = client.get("/api/v1/providers/not-seen/capabilities")
 assert missing.status_code == 404


def test_native_leg_resolution_api_returns_no_canonical_leg_for_unverified_source():
 response=client.post("/api/v1/bet-slips/resolve-native-leg",json={
  "provider_id":"unmapped-feed","source_event_id":"event-1",
  "source_market_id":"market-1","source_selection_id":"selection-1",
  "sport":"football","source_period":"90min",
 })
 assert response.status_code==200
 assert response.json()["status"]=="unmapped"
 assert response.json()["canonical_leg"] is None
 invalid=client.post("/api/v1/bet-slips/resolve-native-leg",json={
  "provider_id":"feed-a","source_event_id":"event-1",
 })
 assert invalid.status_code==422


def test_portability_mapping_api_is_read_only_and_filterable():
 response=client.get("/api/v1/bet-slips/mappings")
 assert response.status_code==200
 assert "mapping_counts" in response.json()["summary"]
 summary=client.get("/api/v1/bet-slips/mappings/summary")
 assert summary.status_code==200
 assert summary.json()["verified_mapping_total"]==0
 invalid=client.get("/api/v1/bet-slips/mappings?scope=unknown")
 assert invalid.status_code==422


def test_bet_slip_portability_api_is_explicit_about_code_generation():
 leg={"canonical_event_id":"event-1","sport":"football","canonical_market_id":"match_result",
 "selection_key":"home","market_period":"full_time","line":None}
 offer={**leg,"bookmaker_id":"book-b","destination_market_id":"market-1",
 "destination_selection_id":"home","odds_decimal":1.9,"market_status":"open",
 "event_identity_status":"verified","market_mapping_status":"verified",
 "settlement_status":"comparable","freshness_status":"fresh","captured_at":"2026-11-28T12:00:00Z"}
 r=client.post("/api/v1/bet-slips/portability-check",json={"source_bookmaker_id":"book-a",
 "destination_bookmaker_id":"book-b","source_legs":[leg],"destination_offers":[offer],"stake":100})
 assert r.status_code==200 and r.json()["status"]=="mapped_pending_booking"
 assert r.json()["booking_code_generation"]["status"]=="not_available"
 invalid=client.post("/api/v1/bet-slips/portability-check",json={"source_bookmaker_id":"a",
 "destination_bookmaker_id":"b","source_legs":[]})
 assert invalid.status_code==422


def test_provider_health_api_reports_observed_health_and_unknown_provider(monkeypatch):
 from app import main as main_module

 class FakeStore:
  def provider_health_report(self, provider=None, stale_after_seconds=1800):
   providers = {
    "known-feed": {"provider_id": "known-feed", "health_status": "degraded"}
   }
   if provider:
    providers = {key: value for key, value in providers.items() if key == provider}
   return {
    "provider_filter": provider,
    "provider_count": len(providers),
    "stale_after_seconds": stale_after_seconds,
    "providers": providers,
   }

 monkeypatch.setattr(main_module, "market_store", FakeStore())
 all_sources = client.get("/api/v1/providers/health?stale_after_seconds=900")
 assert all_sources.status_code == 200
 assert all_sources.json()["providers"]["known-feed"]["health_status"] == "degraded"
 one_source = client.get("/api/v1/providers/known-feed/health")
 assert one_source.status_code == 200
 assert one_source.json()["health_status"] == "degraded"
 missing = client.get("/api/v1/providers/not-seen/health")
 assert missing.status_code == 404
 invalid = client.get("/api/v1/providers/health?stale_after_seconds=0")
 assert invalid.status_code == 422

def test_mode_aware_text_submission_api_preserves_user_note_and_stops_before_code_generation():
 source = "Arsenal win @ 1.80\nunclear second pick"
 result = client.post("/api/v1/bet-slips/submissions/text", json={
     "text": source,
     "mode": "my_selections",
     "destination_bookmaker_id": "operator-demo",
 }).json()
 assert result["status"] == "intake_complete"
 assert result["source_evidence"]["extracted_text"] == source
 assert result["workflow_mode"] == "my_selections"
 assert result["interpretation"]["selection_count"] == 1
 assert result["downstream_actions"]["booking_code_generation"] == "not_available"
 assert result["downstream_actions"]["bet_placement"] == "not_supported"


def test_mode_aware_text_submission_rejects_unknown_mode():
 response = client.post("/api/v1/bet-slips/submissions/text", json={
     "text": "Arsenal win",
     "mode": "guess_for_me",
 })
 assert response.status_code == 422

def test_booking_code_adapter_api_starts_empty_and_blocks_conversion_readiness():
 report = client.get("/api/v1/bet-slips/booking-code-adapters")
 assert report.status_code == 200
 assert report.json()["registered_operator_count"] == 0
 assert report.json()["public_registration_enabled"] is False
 readiness = client.post("/api/v1/bet-slips/booking-code-adapters/conversion-readiness", json={
     "source_operator_id": "operator-a",
     "destination_operator_id": "operator-b",
 })
 assert readiness.status_code == 200
 assert readiness.json()["status"] == "blocked"
 assert "verified_source_decoder_unavailable" in readiness.json()["blockers"]
 assert "verified_destination_encoder_unavailable" in readiness.json()["blockers"]

def test_booking_code_conversion_endpoint_is_disabled_by_default_and_does_not_echo_code(monkeypatch):
 monkeypatch.delenv("FOOTBALL_INTEL_ENABLE_BOOKING_CODE_CONVERSION", raising=False)
 secret_code = "DO-NOT-ECHO-THIS-SOURCE-CODE"
 response = client.post("/api/v1/bet-slips/convert-booking-code", json={
     "source_operator_id": "source-operator",
     "destination_operator_id": "destination-operator",
     "source_booking_code": secret_code,
 })
 assert response.status_code == 503
 assert secret_code not in response.text


def test_enabled_booking_code_endpoint_still_blocks_without_real_adapters(monkeypatch):
 monkeypatch.setenv("FOOTBALL_INTEL_ENABLE_BOOKING_CODE_CONVERSION", "true")
 secret_code = "DO-NOT-ECHO-THIS-SOURCE-CODE"
 response = client.post("/api/v1/bet-slips/convert-booking-code", json={
     "source_operator_id": "source-operator",
     "destination_operator_id": "destination-operator",
     "source_booking_code": secret_code,
 })
 assert response.status_code == 200
 assert response.json()["status"] == "blocked_adapter_support"
 assert secret_code not in response.text
 assert response.json()["booking_code_generation"]["destination_booking_code"] is None


def test_booking_code_conversion_enabled_endpoint_validates_source_code_and_snapshot_window(monkeypatch):
 monkeypatch.setenv("FOOTBALL_INTEL_ENABLE_BOOKING_CODE_CONVERSION", "true")
 response = client.post("/api/v1/bet-slips/convert-booking-code", json={
     "source_operator_id": "source-operator",
     "destination_operator_id": "destination-operator",
     "source_booking_code": " ",
 })
 assert response.status_code == 422

def test_third_party_conversion_requires_enablement_and_internal_token(monkeypatch):
 monkeypatch.delenv("FOOTBALL_INTEL_ENABLE_MANAGE_BET_CODES", raising=False)
 response = client.post("/api/v1/bet-slips/convert-via-third-party", json={
     "source_code": "PRIVATE", "source_bookmaker": "sportybet",
     "destination_bookmaker": "bet9ja", "allow_third_party_processing": True,
 })
 assert response.status_code == 503
 monkeypatch.setenv("FOOTBALL_INTEL_ENABLE_MANAGE_BET_CODES", "true")
 response = client.post("/api/v1/bet-slips/convert-via-third-party", json={
     "source_code": "PRIVATE", "source_bookmaker": "sportybet",
     "destination_bookmaker": "bet9ja", "allow_third_party_processing": True,
 })
 assert response.status_code == 401


def test_third_party_conversion_requires_explicit_data_processing_consent(monkeypatch):
 monkeypatch.setenv("FOOTBALL_INTEL_ENABLE_MANAGE_BET_CODES", "true")
 monkeypatch.setenv("FOOTBALL_INTEL_MANAGE_BET_CODES_ACCESS_TOKEN", "internal-test-token")
 monkeypatch.setenv("MANAGE_BET_CODES_API_KEY", "mbc_live_test")
 response = client.post("/api/v1/bet-slips/convert-via-third-party",
     headers={"X-Integration-Access-Token": "internal-test-token"},
     json={"source_code": "PRIVATE", "source_bookmaker": "sportybet",
           "destination_bookmaker": "bet9ja", "allow_third_party_processing": False})
 assert response.status_code == 422
 assert "PRIVATE" not in response.text

def test_selection_drafts_api_parses_explicit_format_and_preserves_ambiguous_rows():
 response = client.post("/api/v1/bet-slips/submissions/selection-drafts", json={
     "extracted_text": "Arsenal vs Chelsea | Match Result | Arsenal | 1.80\nArsenal win @ 1.80",
     "mode": "my_selections",
 })
 assert response.status_code == 200
 body = response.json()
 assert body["draft_count"] == 1
 assert body["drafts"][0]["event_description"] == "Arsenal vs Chelsea"
 assert body["drafts"][0]["status"] == "awaiting_user_confirmation"
 assert len(body["unresolved_lines"]) == 1
 assert body["drafts"][0]["canonical_event_id"] is None


def test_selection_drafts_api_rejects_ai_predictions_mode():
 response = client.post("/api/v1/bet-slips/submissions/selection-drafts", json={
     "extracted_text": "Arsenal vs Chelsea | Match Result | Arsenal | 1.80",
     "mode": "ai_predictions",
 })
 assert response.status_code == 422


def test_confirmed_selection_resolution_api_blocks_without_verified_source_mappings():
 response = client.post("/api/v1/bet-slips/selections/resolve-confirmed", json={
     "selections": [{
         "user_confirmed": True,
         "provider_id": "unmapped-feed",
         "source_event_id": "event-a",
         "source_market_id": "market-a",
         "source_selection_id": "selection-a",
         "sport": "football",
         "source_period": "90min",
     }]
 })
 assert response.status_code == 200
 body = response.json()
 assert body["status"] == "blocked_requires_confirmation_or_mapping_review"
 assert body["canonical_legs"] is None
 assert body["booking_code_generation"]["destination_booking_code"] is None


def test_confirmed_selection_resolution_api_requires_explicit_confirmation():
 response = client.post("/api/v1/bet-slips/selections/resolve-confirmed", json={
     "selections": [{
         "user_confirmed": False,
         "provider_id": "feed-a",
         "source_event_id": "event-a",
         "source_market_id": "market-a",
         "source_selection_id": "selection-a",
         "sport": "football",
         "source_period": "90min",
     }]
 })
 assert response.status_code == 200
 assert response.json()["legs"][0]["status"] == "awaiting_user_confirmation"
 assert response.json()["canonical_legs"] is None

def test_fixture_search_api_returns_empty_when_no_persisted_fixture_matches(monkeypatch):
 class EmptyStore:
  def fixture_candidates(self, **kwargs):
   return []
 monkeypatch.setattr("app.api.features.market_snapshot_store", EmptyStore())
 response = client.post("/api/v1/bet-slips/fixtures/search", json={
     "event_description": "Arsenal vs Chelsea",
     "sport": "football",
 })
 assert response.status_code == 200
 assert response.json()["status"] == "no_stored_fixture_candidates"
 assert response.json()["candidates"] == []


def test_fixture_search_api_rejects_invalid_event_query():
 response = client.post("/api/v1/bet-slips/fixtures/search", json={
     "event_description": " ",
 })
 assert response.status_code == 422


def test_confirm_stored_fixture_selection_api_requires_fresh_evidence_and_explicit_confirmation(monkeypatch):
  from datetime import datetime, timezone

  class FakeStore:
   def snapshots_for_event(self, provider, event_id, limit=1):
    return [{
     "scan_id": "api-review-scan",
     "captured_at": datetime.now(timezone.utc).isoformat(),
     "markets": [{
      "source_market_id": "market-1", "source_book_id": "book-1",
      "source_book_name": "Example Book", "name": "Match Result",
      "period": "90min", "line": None, "status": "active",
      "selections": [{"source_selection_id": "home", "name": "Arsenal", "odds_decimal": 1.85}],
     }],
    }]
   def scan_history(self, limit=500):
    return [{"scan_id": "api-review-scan", "report": {"data_quality_audits": [{
     "source_event_id": "event-1", "status": "pass", "safe_for_downstream_processing": True,
    }]}}]
   def event_sport(self, provider, event_id):
    return "football"
  class VerifiedRegistry:
   def resolve_native_leg(self, **kwargs):
    return {"status": "resolved", "mapping_status": "verified", "canonical_leg": {
     "canonical_event_id": "canonical-event", "sport": "football",
     "canonical_market_id": "match_result", "selection_key": "home",
     "market_period": "90min", "line": None,
    }}
  monkeypatch.setattr("app.api.features.market_snapshot_store", FakeStore())
  monkeypatch.setattr("app.api.features.portability_mapping_registry", VerifiedRegistry())
  payload = {
   "provider_id": "feed-a", "source_event_id": "event-1",
   "source_market_id": "market-1", "source_selection_id": "home",
   "source_book_id": "book-1", "user_confirmed": True,
  }
  preview = client.post("/api/v1/bet-slips/fixtures/review-selection", json=payload)
  assert preview.status_code == 200
  assert preview.json()["status"] == "selection_review_ready", preview.json()
  response = client.post("/api/v1/bet-slips/fixtures/confirm-selection", json=payload)
  assert response.status_code == 200
  assert response.json()["status"] == "ready_for_destination_offer_check"
  assert response.json()["booking_code_generation"]["destination_booking_code"] is None


def test_confirm_stored_fixture_selection_api_rejects_missing_bookmaker_id():
  response = client.post("/api/v1/bet-slips/fixtures/confirm-selection", json={
   "provider_id": "feed-a", "source_event_id": "event-1",
   "source_market_id": "market-1", "source_selection_id": "home",
   "user_confirmed": True,
  })
  assert response.status_code == 422



def test_multi_leg_selection_confirmation_api_is_all_or_nothing(monkeypatch):
  from datetime import datetime, timezone

  class FakeStore:
   def snapshots_for_event(self, provider, event_id, limit=1):
    return [{
     "scan_id": "batch-scan",
     "captured_at": datetime.now(timezone.utc).isoformat(),
     "markets": [{
      "source_market_id": "market-1", "source_book_id": "book-1",
      "source_book_name": "Example Book", "name": "Match Result",
      "period": "90min", "line": None, "status": "active",
      "selections": [
       {"source_selection_id": "home", "name": "Arsenal", "odds_decimal": 1.85},
       {"source_selection_id": "draw", "name": "Draw", "odds_decimal": 3.4},
      ],
     }],
    }]
   def scan_history(self, limit=500):
    return [{"scan_id": "batch-scan", "report": {"data_quality_audits": [{
     "source_event_id": "event-1", "status": "pass", "safe_for_downstream_processing": True,
    }]}}]
   def event_sport(self, provider, event_id):
    return "football"
  class VerifiedRegistry:
   def resolve_native_leg(self, **kwargs):
    key = "draw" if kwargs.get("selection_name") == "Draw" else "home"
    return {"status": "resolved", "mapping_status": "verified", "canonical_leg": {
     "canonical_event_id": "canonical-event", "sport": "football",
     "canonical_market_id": "match_result", "selection_key": key,
     "market_period": "90min", "line": None,
    }}
  monkeypatch.setattr("app.api.features.market_snapshot_store", FakeStore())
  monkeypatch.setattr("app.api.features.portability_mapping_registry", VerifiedRegistry())
  response = client.post("/api/v1/bet-slips/fixtures/confirm-selections", json={
   "selections": [
    {"provider_id": "feed-a", "source_event_id": "event-1", "source_book_id": "book-1",
     "source_market_id": "market-1", "source_selection_id": "home", "user_confirmed": True},
    {"provider_id": "feed-a", "source_event_id": "event-1", "source_book_id": "book-1",
     "source_market_id": "market-1", "source_selection_id": "draw", "user_confirmed": True},
   ]
  })
  assert response.status_code == 200
  assert response.json()["status"] == "ready_for_destination_offer_check"
  assert len(response.json()["canonical_legs"]) == 2


def test_multi_leg_selection_confirmation_api_rejects_empty_slip():
  response = client.post("/api/v1/bet-slips/fixtures/confirm-selections", json={"selections": []})
  assert response.status_code == 422


def test_integrations_status_reports_only_secret_presence_and_local_scan_history(monkeypatch):
 from app import main as main_module

 class FakeStore:
  def scan_history(self, limit=100):
   assert limit == 500
   return [{
    "provider": "oddsrelay-raw-ng",
    "status": "complete",
    "started_at": "2026-11-29T08:00:00+00:00",
    "completed_at": "2026-11-29T08:00:03+00:00",
    "scan_date": "2026-11-29",
    "package": "raw",
    "report": {
     "books_discovered": 8,
     "sports_discovered": 4,
     "competitions_discovered": 12,
     "events_discovered": 31,
     "events_scanned": 31,
     "markets_received": 465,
     "selections_received": 1395,
     "failures": [],
     "coverage_warnings": [],
    },
   }]

  def provider_health_report(self, provider=None):
   return {"providers": {provider: {
    "provider_id": provider,
    "health_status": "healthy",
    "last_successful_scan_at": "2026-11-29T08:00:03+00:00",
   }}}

 monkeypatch.setattr(main_module, "market_store", FakeStore())
 monkeypatch.setenv("ODDSRELAY_API_KEY", "must-never-be-returned")
 monkeypatch.delenv("SPORTRADAR_ODDS_API_KEY", raising=False)

 response = client.get("/api/v1/integrations/status")
 assert response.status_code == 200
 body = response.json()
 assert body["external_requests_made"] is False
 assert body["provider_credentials_or_secret_values_returned"] is False

 by_id = {item["provider_id"]: item for item in body["integrations"]}
 oddsrelay = by_id["oddsrelay-raw-ng"]
 assert oddsrelay["credential_configured"] is True
 assert oddsrelay["successful_scan_recorded"] is True
 assert oddsrelay["status"] == "scan_recorded_entitlement_and_rights_unverified"
 assert oddsrelay["last_scan"]["books_discovered"] == 8
 assert oddsrelay["last_scan"]["events_scanned"] == 31
 assert oddsrelay["local_scan_health"]["health_status"] == "healthy"
 assert oddsrelay["commercial_data_rights"] == "not_verified"

 sportradar = by_id["sportradar-prematch"]
 assert sportradar["credential_configured"] is False
 assert sportradar["status"] == "not_configured"
 odds_api = by_id["the-odds-api-v4"]
 assert odds_api["credential_configured"] is False
 assert odds_api["region"] == "international_regions_only"
 assert odds_api["status"] == "not_configured"
 assert "must-never-be-returned" not in response.text


def test_integrations_status_does_not_equate_a_key_with_live_access(monkeypatch):
 from app import main as main_module

 class EmptyStore:
  def scan_history(self, limit=100):
   return []

  def provider_health_report(self, provider=None):
   return {"providers": {}}

 monkeypatch.setattr(main_module, "market_store", EmptyStore())
 monkeypatch.setenv("ODDSRELAY_API_KEY", "configured-but-not-connected")
 monkeypatch.setenv("SPORTRADAR_ODDS_API_KEY", "configured-but-not-connected-too")
 monkeypatch.setenv("THE_ODDS_API_KEY", "third-key-must-not-leak")

 body = client.get("/api/v1/integrations/status").json()
 by_id = {item["provider_id"]: item for item in body["integrations"]}
 assert by_id["oddsrelay-raw-ng"]["status"] == "key_configured_not_verified"
 assert by_id["sportradar-prematch"]["status"] == "key_configured_not_verified"
 assert by_id["the-odds-api-v4"]["status"] == "key_configured_not_verified"
 assert by_id["the-odds-api-v4"]["credential_configured"] is True
 assert by_id["the-odds-api-v4"]["complete_market_coverage"] == "not_established"
 assert by_id["oddsrelay-raw-ng"]["provider_entitlement"] == "not_verified_by_this_endpoint"
 assert all(item["complete_market_coverage"] == "not_established" for item in body["integrations"])
 assert "configured-but-not-connected" not in str(body)
 assert "third-key-must-not-leak" not in str(body)



def test_model_comparison_api_uses_verified_common_sample_only(monkeypatch):
 monkeypatch.setenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "comparison-operator-secret")
 forecasts = []
 for model_id, version, confidence in [("baseline", "1", 0.60), ("candidate", "2", 0.65)]:
  for index, outcome in enumerate(["home", "away", "draw", "home", "away"]):
   probabilities = {
    "home": confidence if outcome == "home" else (1-confidence)/2,
    "draw": confidence if outcome == "draw" else (1-confidence)/2,
    "away": confidence if outcome == "away" else (1-confidence)/2,
   }
   forecasts.append({
    "model_id": model_id,
    "model_version": version,
    "canonical_event_id": f"event-{index}",
    "event_start": f"2026-12-{index+1:02d}T18:00:00Z",
    "predicted_at": f"2026-12-{index+1:02d}T10:00:00Z",
    "market_key": "three_way_result",
    "selection_key": "full_time",
    "probabilities": probabilities,
    "outcome": outcome,
    "outcome_verified": True,
   })
 forecasts.append({**forecasts[0], "model_id": "baseline", "canonical_event_id": "not-verified", "outcome_verified": False})
 response = client.post("/api/v1/models/compare", headers={"X-Model-Registry-Token": "comparison-operator-secret"}, json={
  "forecasts": forecasts, "class_order": ["home", "draw", "away"],
  "minimum_common_events": 5,
 })
 assert response.status_code == 200
 body = response.json()
 assert body["status"] == "compared"
 assert body["common_sample_size"] == 5
 assert body["rejected_unverified_count"] == 1
 assert len(body["paired_deltas"]) == 1


def test_model_comparison_api_rejects_missing_class_order(monkeypatch):
 monkeypatch.setenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "comparison-operator-secret")
 response = client.post("/api/v1/models/compare", headers={"X-Model-Registry-Token": "comparison-operator-secret"}, json={"forecasts": []})
 assert response.status_code == 422


def test_model_registry_endpoints_fail_closed_without_operator_token(monkeypatch):
 monkeypatch.delenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", raising=False)
 response = client.get("/api/v1/models/registry")
 assert response.status_code == 503
 assert response.json()["detail"] == "model_registry_operator_token_not_configured"


def test_odds_movement_api_fails_closed_when_snapshot_has_no_quality_audit(monkeypatch):
 from app import main as main_module

 class StoreWithoutAudit:
  def snapshots_for_event(self, provider, event_id, limit=1):
   return [{"scan_id": "scan-missing", "captured_at": "2026-12-03T10:00:00Z", "markets": []}]
  def scan_history(self, limit=500):
   return []
  def selection_price_history(self, *args, **kwargs):
   raise AssertionError("unverified snapshot must not reach price history")

 monkeypatch.setattr(main_module, "market_store", StoreWithoutAudit())
 response = client.get("/api/v1/providers/feed-a/events/event-1/markets/market-1/selections/home/movement")
 assert response.status_code == 200
 assert response.json()["status"] == "blocked_market_data_quality"
 assert response.json()["observations"] == []
