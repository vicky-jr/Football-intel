"""Unified evidence-first event analysis orchestration.

Combines context coverage and optional market-value assessment without
inventing missing evidence or probabilities. An incomplete research record
cannot be promoted to a decision candidate.
"""
from __future__ import annotations

from typing import Any

from app.services.match_factor_coverage import assess_factor_coverage
from app.services.market_value import assess_market_value


def build_event_analysis_report(
    *,
    sport: str,
    as_of: str,
    event_start: str,
    observations: list[dict[str, Any]],
    market_assessment: dict[str, Any] | None = None,
    additional_domains: list[str] | tuple[str, ...] = (),
) -> dict[str, Any]:
    """Build an auditable report; missing inputs produce explicit abstention."""
    coverage = assess_factor_coverage(
        sport=sport,
        as_of=as_of,
        event_start=event_start,
        observations=observations,
        additional_domains=additional_domains,
    )

    market_result = None
    if market_assessment is not None:
        if not isinstance(market_assessment, dict):
            raise ValueError("market_assessment must be an object")
        required = {
            "model_probability", "probability_lower", "probability_upper",
            "decimal_odds",
        }
        missing = sorted(required - set(market_assessment))
        if missing:
            raise ValueError("market_assessment is missing: " + ", ".join(missing))
        market_result = assess_market_value(
            model_probability=market_assessment["model_probability"],
            probability_lower=market_assessment["probability_lower"],
            probability_upper=market_assessment["probability_upper"],
            decimal_odds=market_assessment["decimal_odds"],
            model_calibrated=market_assessment.get("model_calibrated") is True,
            market_mapping_verified=market_assessment.get("market_mapping_verified") is True,
            settlement_verified=market_assessment.get("settlement_verified") is True,
            bookmaker_availability_verified=market_assessment.get("bookmaker_availability_verified") is True,
            quote_freshness=market_assessment.get("quote_freshness", "unknown"),
            minimum_expected_value=market_assessment.get("minimum_expected_value", 0.0),
        )

    blockers: list[str] = []
    if coverage["coverage_status"] != "reviewed_with_documented_exclusions":
        blockers.append("event_context_coverage_incomplete")
    if market_assessment is None:
        blockers.append("market_assessment_not_supplied")
    elif market_result and market_result["status"] != "value_candidate":
        blockers.extend("market_" + reason for reason in market_result["blocking_reasons"])
        if market_result["status"] == "no_robust_value":
            blockers.append("no_robust_value_at_supplied_price")

    status = "eligible_for_independent_review" if not blockers else "abstain"
    return {
        "status": status,
        "decision_scope": "research_readiness_not_a_bet_instruction",
        "sport": coverage["sport"],
        "as_of": coverage["as_of"],
        "event_start": coverage["event_start"],
        "factor_coverage": coverage,
        "market_assessment": market_result,
        "blocking_reasons": sorted(set(blockers)),
        "next_step": (
            "Submit the report for independent adversarial review and verify all evidence against its original sources."
            if status == "eligible_for_independent_review"
            else "Investigate missing context and/or supply a verified, calibrated market assessment; do not manufacture missing inputs."
        ),
        "limitations": [
            "This orchestrator does not discover sources, fetch live bookmaker prices, or generate model probabilities.",
            "Coverage completeness means every catalogued domain was documented, not that every conceivable factor was found.",
            "An eligible report is only ready for independent review; it is not a prediction guarantee or staking instruction.",
        ],
    }
