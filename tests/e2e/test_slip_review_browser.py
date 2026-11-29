"""Browser end-to-end coverage for the core slip-to-destination workflow.

The real FastAPI application serves the page and static assets. External evidence
endpoints are replaced with deterministic fixtures so the test is repeatable and
does not imply that a live bookmaker feed is connected.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.parse import urlparse

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def football_intel_url(tmp_path):
    """Run an isolated local FastAPI process for the real browser application."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    base_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["FOOTBALL_INTEL_ENV"] = "development"
    env["FOOTBALL_INTEL_REQUIRE_AUTH"] = "false"
    env["FOOTBALL_INTEL_DB_PATH"] = str(tmp_path / "browser-e2e.sqlite3")

    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Football Intel web process exited before becoming healthy")
            try:
                response = httpx.get(f"{base_url}/health", timeout=0.5)
                if response.status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.15)
        else:
            raise RuntimeError("Football Intel web process did not become healthy")
        yield base_url
    finally:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _json_response(route, payload, status=200):
    route.fulfill(
        status=status,
        content_type="application/json",
        body=json.dumps(payload),
    )


def test_user_can_review_a_slip_and_compare_destination_offers_in_browser(football_intel_url):
    """Exercise intake, fixture matching, confirmation and stored portability in Chromium."""
    captured = {}
    canonical_leg = {
        "canonical_event_id": "event-canonical-1",
        "sport": "football",
        "canonical_market_id": "match_result",
        "selection_key": "home",
        "market_period": "full_time",
        "line": None,
    }

    def api_fixture(route):
        request = route.request
        path = urlparse(request.url).path
        method = request.method

        if path == "/api/v1/auth/config":
            route.continue_()
            return

        if path == "/api/v1/integrations/status" and method == "GET":
            _json_response(route, {
                "integrations": [
                    {
                        "provider_id": "oddsrelay-raw-ng",
                        "display_name": "OddsRelay Raw Odds",
                        "region": "ng",
                        "package": "raw",
                        "credential_configured": False,
                        "status": "not_configured",
                        "successful_scan_recorded": False,
                        "last_scan": None,
                        "local_scan_health": None,
                        "provider_entitlement": "not_verified_by_this_endpoint",
                        "commercial_data_rights": "not_verified",
                        "complete_market_coverage": "not_established",
                        "next_step": "Configure and verify provider access.",
                    },
                    {
                        "provider_id": "sportradar-prematch",
                        "display_name": "Sportradar Odds Comparison",
                        "region": "not_established",
                        "package": "prematch",
                        "credential_configured": False,
                        "status": "not_configured",
                        "successful_scan_recorded": False,
                        "last_scan": None,
                        "local_scan_health": None,
                        "provider_entitlement": "not_verified_by_this_endpoint",
                        "commercial_data_rights": "not_verified",
                        "complete_market_coverage": "not_established",
                        "next_step": "Request provider entitlement.",
                    },
                ],
                "checks_performed": ["server_environment_secret_presence", "local_persisted_scan_history"],
                "external_requests_made": False,
                "provider_credentials_or_secret_values_returned": False,
                "note": "Local configuration only.",
            })
            return

        if path == "/api/v1/bet-slips/submissions/text" and method == "POST":
            captured["submission"] = request.post_data_json
            _json_response(route, {
                "submission_id": "submission-e2e-1",
                "status": "intake_complete",
                "workflow_mode": "my_selections",
                "source_evidence": {
                    "source_type": "text",
                    "extracted_text": "Arsenal vs Chelsea | Match Result | Arsenal | 1.80 | 90min",
                },
            })
            return

        if path == "/api/v1/bet-slips/submissions/selection-drafts" and method == "POST":
            _json_response(route, {
                "status": "drafts_awaiting_confirmation",
                "draft_count": 1,
                "drafts": [{
                    "draft_id": "draft-e2e-1",
                    "source_line_number": 1,
                    "raw_text": "Arsenal vs Chelsea | Match Result | Arsenal | 1.80 | 90min",
                    "event_description": "Arsenal vs Chelsea",
                    "market_description": "Match Result",
                    "selection_description": "Arsenal",
                    "odds_decimal": 1.8,
                    "period_description": "90min",
                    "status": "awaiting_user_confirmation",
                    "unresolved_fields": [],
                    "canonical_event_id": None,
                    "canonical_market_id": None,
                    "selection_key": None,
                    "manual_correction": False,
                }],
                "unresolved_lines": [],
            })
            return

        if path == "/api/v1/bet-slips/fixtures/search" and method == "POST":
            captured["fixture_search"] = request.post_data_json
            _json_response(route, {
                "status": "candidates_found",
                "candidate_count": 1,
                "candidates": [{
                    "match_score": 0.99,
                    "status": "requires_user_confirmation",
                    "event": {
                        "name": "Arsenal vs Chelsea",
                        "home": "Arsenal",
                        "away": "Chelsea",
                        "competition": "Premier League",
                        "start_time": "2026-12-01T18:00:00+00:00",
                        "provider": "fixture-feed",
                        "source_event_id": "fixture-1",
                    },
                    "market_evidence": {
                        "freshness": "fresh",
                        "markets": [{
                            "name": "Match Result",
                            "period": "90min",
                            "source_market_id": "market-1",
                            "source_book_id": "sportybet-feed-id",
                            "source_book_name": "SportyBet",
                            "selections": [{
                                "name": "Arsenal",
                                "source_selection_id": "selection-home",
                                "odds_decimal": 1.8,
                            }],
                        }],
                    },
                }],
            })
            return

        if path == "/api/v1/bet-slips/fixtures/review-selection" and method == "POST":
            captured["selection_review"] = request.post_data_json
            _json_response(route, {
                "status": "selection_review_ready",
                "review_status": "awaiting_user_confirmation",
                "selection": {
                    "provider_id": "fixture-feed",
                    "source_event_id": "fixture-1",
                    "source_market_id": "market-1",
                    "source_selection_id": "selection-home",
                    "source_book_id": "sportybet-feed-id",
                    "source_book_name": "SportyBet",
                    "market_name": "Match Result",
                    "market_period": "90min",
                    "market_line": None,
                    "market_status": "open",
                    "selection_name": "Arsenal",
                    "odds_decimal": 1.8,
                    "snapshot_captured_at": "2026-11-29T07:00:00+00:00",
                    "snapshot_freshness": "fresh",
                    "selectable_for_next_step": True,
                },
                "next_step": "Confirm this exact selection.",
            })
            return

        if path == "/api/v1/bet-slips/fixtures/confirm-selections" and method == "POST":
            captured["confirmation"] = request.post_data_json
            _json_response(route, {
                "status": "ready_for_destination_offer_check",
                "canonical_legs": [canonical_leg],
                "next_step": "Run the stored destination-offer check.",
                "booking_code_generation": {"status": "not_available"},
                "bet_placement": "not_supported",
            })
            return

        if path == "/api/v1/bookmakers" and method == "GET":
            _json_response(route, {
                "count": 3,
                "bookmakers": [
                    {
                        "operator_id": "sportybet",
                        "display_name": "SportyBet",
                        "aliases": ["sportybet"],
                        "integration_status": "connected",
                        "verification_status": "verified",
                    },
                    {
                        "operator_id": "bet9ja",
                        "display_name": "Bet9ja",
                        "aliases": [],
                        "integration_status": "connected",
                        "verification_status": "verified",
                    },
                    {
                        "operator_id": "betway",
                        "display_name": "Betway",
                        "aliases": [],
                        "integration_status": "not_connected",
                        "verification_status": "not_verified",
                    },
                ],
                "coverage_note": "Test fixture directory.",
            })
            return

        if path == "/api/v1/bet-slips/portability-check-stored" and method == "POST":
            captured["portability"] = request.post_data_json
            _json_response(route, {
                "source_bookmaker_id": "sportybet",
                "destination_bookmaker_id": "bet9ja",
                "status": "mapped_pending_booking",
                "source_leg_count": 1,
                "mapped_leg_count": 1,
                "unmapped_or_blocked_leg_count": 0,
                "legs": [{
                    "leg_number": 1,
                    "source_leg": canonical_leg,
                    "status": "mapped",
                    "blockers": [],
                    "destination_offer": {
                        "bookmaker_id": "bet9ja",
                        "destination_market_id": "destination-market-1",
                        "destination_selection_id": "destination-home",
                        "odds_decimal": 1.85,
                        "captured_at": "2026-11-29T07:02:00+00:00",
                        "settlement_profile_id": "bet9ja-match-result-v1",
                        "evidence": {
                            "settlement_comparison": {"comparable": True},
                        },
                    },
                }],
                "destination_combined_decimal_odds": 1.85,
                "stake": 100,
                "potential_return": 185,
                "booking_code_generation": {
                    "status": "not_available",
                    "destination_booking_code": None,
                },
                "verification_note": (
                    "Stored prices are historical observations, not guaranteed live quotes."
                ),
            })
            return

        route.fulfill(
            status=404,
            content_type="application/json",
            body=json.dumps({"detail": f"Unexpected API request: {method} {path}"}),
        )

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route("**/api/v1/**", api_fixture)
        try:
            page.goto(f"{football_intel_url}/app", wait_until="networkidle")
            expect(page.locator("#auth-gate")).to_be_hidden()
            expect(page.locator("#provider-connection-grid")).to_contain_text("OddsRelay Raw Odds")
            expect(page.locator("#provider-connection-grid")).to_contain_text("Not configured")
            expect(page.locator("#connections-status")).to_contain_text("0 provider key(s) configured")
            expect(page.locator("#bookmaker-directory-list")).to_contain_text("SportyBet")
            expect(page.locator("#bookmaker-directory-list")).to_contain_text("Bet9ja")

            page.locator("#source-text").fill(
                "Arsenal vs Chelsea | Match Result | Arsenal | 1.80 | 90min"
            )
            page.get_by_role("button", name="Read and prepare selections").click()
            expect(page.get_by_role("heading", name="Arsenal vs Chelsea")).to_be_visible()

            page.get_by_role("button", name="Find fixture and markets").click()
            expect(page.get_by_role("heading", name="Match Result")).to_be_visible()
            page.get_by_role("button", name="Review + add").click()
            expect(page.locator("#slip-list")).to_contain_text("SportyBet")

            page.locator("#slip-list input[type='checkbox']").check()
            page.get_by_role("button", name="Confirm complete slip").click()
            expect(page.locator("#portability-section")).to_be_visible()
            expect(page.locator("#portability-source-bookmaker")).to_have_value("sportybet")

            page.locator("#portability-destination-bookmaker").select_option("bet9ja")
            page.locator("#portability-stake").fill("100")
            page.get_by_role("button", name="Check destination offers").click()

            expect(page.locator(".portability-summary")).to_contain_text("mapped pending booking")
            expect(page.locator("#portability-result")).to_contain_text("Observed decimal price: 1.85")
            expect(page.locator("#portability-result")).to_contain_text("Combined destination odds (stored observation): 1.850")
            expect(page.locator("#portability-result")).to_contain_text("Illustrative potential return on the entered stake: 185.00")
            expect(page.locator("#portability-result")).to_contain_text("No booking code is generated and no bet is placed.")

            assert captured["submission"]["text"].startswith("Arsenal vs Chelsea")
            assert captured["fixture_search"]["event_description"] == "Arsenal vs Chelsea"
            assert captured["selection_review"]["source_book_id"] == "sportybet-feed-id"
            assert captured["confirmation"]["selections"][0]["user_confirmed"] is True
            assert captured["portability"]["source_bookmaker_id"] == "sportybet"
            assert captured["portability"]["destination_bookmaker_id"] == "bet9ja"
            assert captured["portability"]["source_legs"] == [canonical_leg]
            assert captured["portability"]["stake"] == 100

            # A changed destination must clear the old comparison result.
            page.locator("#portability-destination-bookmaker").select_option("betway")
            expect(page.locator("#portability-result")).to_be_empty()
            expect(page.locator("#portability-status")).to_contain_text(
                "Bookmaker choice changed"
            )
        finally:
            browser.close()



def test_signed_in_user_can_review_and_revoke_another_session_in_browser(football_intel_url):
    """The account panel exposes session metadata, never tokens, and revokes only another device."""
    captured = {"session_reads": 0, "revoked": False}

    def account_api(route):
        request = route.request
        path = urlparse(request.url).path
        if path == "/api/v1/ai-research/providers" and request.method == "GET":
            _json_response(route, {
                "providers": [
                    {
                        "provider_id": "ollama",
                        "name": "Ollama (local)",
                        "kind": "local",
                        "configured": True,
                        "enabled": False,
                        "model": "qwen3:4b",
                        "billing_mode": "local_hardware_no_provider_api_fee",
                        "status": "not_enabled",
                        "note": "The local Ollama service is not enabled on this server.",
                    },
                    {
                        "provider_id": "openrouter",
                        "name": "OpenRouter free models",
                        "kind": "cloud",
                        "configured": False,
                        "enabled": False,
                        "model": "openrouter/free",
                        "billing_mode": "free_models_only",
                        "status": "api_key_not_configured",
                        "note": "No OpenRouter key configured.",
                    },
                    {
                        "provider_id": "gemini",
                        "name": "Google Gemini API",
                        "kind": "cloud",
                        "configured": False,
                        "enabled": False,
                        "model": None,
                        "billing_mode": "operator_confirmed_free_tier_only",
                        "status": "api_key_or_model_not_configured",
                        "note": "No Gemini key configured.",
                    },
                ],
                "privacy": {
                    "cloud_calls_require_explicit_consent": True,
                    "local_ollama_calls_stay_on_the_configured_server": True,
                    "review_packets_are_not_saved_by_this_endpoint": True,
                },
            })
            return
        if path == "/api/v1/ai-research/reviews" and request.method == "POST":
            captured["ai_review_request"] = request.post_data_json
            captured["ai_review_csrf"] = request.headers.get("x-csrf-token")
            _json_response(route, {
                "run_id": "ai-review-e2e-1",
                "created_at": "2026-11-29T09:30:00+00:00",
                "task": "general_review",
                "provider_results": [],
                "manual_reviews": [{
                    "provider_id": "manual",
                    "reviewer": "Claude (manual)",
                    "status": "user_supplied",
                    "response": "Check sample sizes before trusting the claim.",
                }],
                "skipped_providers": [],
                "completed_provider_count": 0,
                "failed_provider_count": 0,
                "aggregation": {
                    "status": "independent_reviews_only",
                    "message": "Opinions are not averaged into a calibrated probability.",
                },
                "persistence": "not_saved",
                "external_processing_consent": False,
            })
            return
        if path == "/api/v1/integrations/status" and request.method == "GET":
            _json_response(route, {
                "integrations": [],
                "external_requests_made": False,
                "provider_credentials_or_secret_values_returned": False,
            })
            return
        if path == "/api/v1/bookmakers" and request.method == "GET":
            _json_response(route, {"count": 0, "bookmakers": []})
            return
        if path == "/api/v1/auth/data-export" and request.method == "GET":
            route.fulfill(
                status=200,
                content_type="application/json",
                headers={"Content-Disposition": 'attachment; filename="football-intel-account-export.json"'},
                body=json.dumps({
                    "format": "football-intel-account-export",
                    "format_version": 1,
                    "account": {"email": "analyst@example.test"},
                    "data": {},
                    "not_included": {"passwords_and_password_hashes": "never exported"},
                }),
            )
            return
        if path == "/api/v1/auth/account" and request.method == "DELETE":
            captured["account_delete_request"] = request.post_data_json
            captured["account_delete_csrf"] = request.headers.get("x-csrf-token")
            _json_response(route, {
                "status": "account_deleted",
                "deleted_records": {"auth_users": 1, "analyst_projects": 2},
            })
            return
        if path == "/api/v1/auth/config" and request.method == "GET":
            _json_response(route, {
                "authentication_required": True,
                "registration_enabled": False,
                "session_hours": 12,
                "password_minimum_length": 12,
            })
            return
        if path == "/api/v1/auth/me" and request.method == "GET":
            _json_response(route, {
                "authenticated": True,
                "user": {
                    "user_id": "user-e2e",
                    "email": "analyst@example.test",
                    "display_name": "Analyst",
                    "created_at": "2026-11-01T09:00:00+00:00",
                },
            })
            return
        if path == "/api/v1/bet-slips/submissions/history" and request.method == "GET":
            _json_response(route, {
                "retention_days": 90,
                "max_saved_per_account": 200,
                "submissions": [],
            })
            return
        if path == "/api/v1/auth/security-events" and request.method == "GET":
            _json_response(route, {
                "count": 3,
                "retention_days": 180,
                "events": [
                    {"event_id": "event-1", "event_type": "login_succeeded", "occurred_at": "2026-11-29T07:00:00+00:00"},
                    {"event_id": "event-2", "event_type": "login_failed", "occurred_at": "2026-11-28T16:00:00+00:00"},
                    {"event_id": "event-3", "event_type": "session_revoked", "occurred_at": "2026-11-27T08:00:00+00:00"},
                ],
            })
            return
        if path == "/api/v1/auth/sessions" and request.method == "GET":
            captured["session_reads"] += 1
            sessions = [{
                "session_id": "current-session-id",
                "created_at": "2026-11-29T07:00:00+00:00",
                "expires_at": "2026-11-29T19:00:00+00:00",
                "is_current": True,
            }]
            if not captured["revoked"]:
                sessions.append({
                    "session_id": "other-session-id",
                    "created_at": "2026-11-28T18:00:00+00:00",
                    "expires_at": "2026-11-29T06:00:00+00:00",
                    "is_current": False,
                })
            _json_response(route, {"sessions": sessions, "active_count": len(sessions)})
            return
        if path == "/api/v1/auth/sessions/other-session-id/revoke" and request.method == "POST":
            captured["csrf_header"] = request.headers.get("x-csrf-token")
            captured["revoked"] = True
            _json_response(route, {"status": "session_revoked", "session_id": "other-session-id"})
            return
        route.fulfill(
            status=404,
            content_type="application/json",
            body=json.dumps({"detail": f"Unexpected API request: {request.method} {path}"}),
        )

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context()
        context.add_cookies([{
            "name": "fi_csrf",
            "value": "browser-e2e-csrf-token",
            "url": football_intel_url,
        }])
        page = context.new_page()
        page.route("**/api/v1/**", account_api)
        try:
            page.goto(f"{football_intel_url}/app", wait_until="networkidle")
            expect(page.locator("#auth-gate")).to_be_hidden()
            expect(page.locator("#auth-session-bar")).to_be_visible()
            expect(page.locator("#auth-user-label")).to_contain_text("analyst@example.test")
            expect(page.locator("#ai-research-workbench")).to_be_visible()
            expect(page.locator("#ai-provider-grid")).to_contain_text("Ollama (local)")
            expect(page.locator("#ai-provider-grid")).to_contain_text("api key not configured")

            page.locator("#ai-review-question").fill("Challenge this sample claim.")
            page.locator("#ai-manual-reviews-list textarea").first.fill(
                "Check sample sizes before trusting the claim."
            )
            page.get_by_role("button", name="Run independent reviews").click()
            expect(page.locator("#ai-review-results")).to_contain_text("Claude (manual)")
            expect(page.locator("#ai-review-results")).to_contain_text("Opinions are not averaged")
            assert captured["ai_review_request"]["providers"] == []
            assert captured["ai_review_request"]["allow_external_processing"] is False
            assert captured["ai_review_request"]["manual_reviews"][0]["reviewer"] == "Claude (manual)"
            assert captured["ai_review_csrf"] == "browser-e2e-csrf-token"

            page.get_by_role("button", name="Security activity").click()
            expect(page.locator("#security-activity-panel")).to_be_visible()
            expect(page.locator("#security-activity-list")).to_contain_text("Successful sign-in")
            expect(page.locator("#security-activity-list")).to_contain_text("Failed sign-in attempt")
            expect(page.locator("#security-activity-list")).to_contain_text("Session revoked")
            expect(page.locator("#security-activity-status")).to_contain_text("180 days")

            page.get_by_role("button", name="Manage sessions").click()
            expect(page.locator("#session-management-panel")).to_be_visible()
            expect(page.locator("#session-list")).to_contain_text("This device")
            expect(page.locator("#session-list")).to_contain_text("Other active session")
            expect(page.get_by_role("button", name="Revoke session")).to_be_visible()

            page.get_by_role("button", name="Revoke session").click()
            expect(page.locator("#session-management-status")).to_contain_text("1 active session")
            expect(page.locator("#session-list")).to_contain_text("This device")
            expect(page.locator("#session-list")).not_to_contain_text("Other active session")
            expect(page.get_by_role("button", name="Revoke session")).to_have_count(0)

            assert captured["revoked"] is True
            assert captured["csrf_header"] == "browser-e2e-csrf-token"
            assert captured["session_reads"] >= 2
            assert "browser-e2e-csrf-token" not in page.locator("body").inner_text()

            page.get_by_role("button", name="Account data").click()
            expect(page.locator("#account-data-panel")).to_be_visible()
            with page.expect_download() as download_info:
                page.get_by_role("button", name="Download my data").click()
            download = download_info.value
            assert download.suggested_filename == "football-intel-account-export.json"

            page.get_by_role("button", name="Show deletion options").click()
            expect(page.locator("#account-deletion-panel")).to_be_visible()
            page.locator("#account-delete-password").fill("test-account-password")
            page.locator("#account-delete-confirmation").fill("DELETE MY ACCOUNT")
            page.on("dialog", lambda dialog: dialog.accept())
            page.get_by_role("button", name="Permanently delete my account").click()
            expect(page.locator("#auth-gate")).to_be_visible()
            expect(page.locator("#auth-session-bar")).to_be_hidden()
            assert captured["account_delete_request"] == {
                "password": "test-account-password",
                "confirmation": "DELETE MY ACCOUNT",
            }
            assert captured["account_delete_csrf"] == "browser-e2e-csrf-token"
        finally:
            browser.close()
