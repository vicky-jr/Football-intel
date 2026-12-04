"""Evidence-gated market value assessment for calibrated model probabilities.

This evaluates a supplied forecast; it does not manufacture probabilities or
turn bookmaker odds into independent evidence. Missing prerequisites cause abstention.
"""
from __future__ import annotations

import math
from typing import Any


def _probability(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite probability")
    number = float(value)
    if not math.isfinite(number) or not 0 <= number <= 1:
        raise ValueError(f"{field} must be between 0 and 1")
    return number


def assess_market_value(
    *,
    model_probability: float,
    probability_lower: float,
    probability_upper: float,
    decimal_odds: float,
    model_calibrated: bool,
    market_mapping_verified: bool,
    settlement_verified: bool,
    bookmaker_availability_verified: bool,
    quote_freshness: str,
    minimum_expected_value: float = 0.0,
) -> dict[str, Any]:
    """Assess a single binary selection against a verified decimal price.

    The lower confidence bound is used for the conservative edge gate.
    Expected value is per unit stake, before any taxes, fees or stake limits.
    """
    p = _probability(model_probability, "model_probability")
    lower = _probability(probability_lower, "probability_lower")
    upper = _probability(probability_upper, "probability_upper")
    if lower > p or p > upper:
        raise ValueError("probability bounds must contain model_probability")
    if isinstance(decimal_odds, bool) or not isinstance(decimal_odds, (int, float)):
        raise ValueError("decimal_odds must be a finite number greater than 1")
    odds = float(decimal_odds)
    if not math.isfinite(odds) or odds <= 1:
        raise ValueError("decimal_odds must be a finite number greater than 1")
    if isinstance(minimum_expected_value, bool) or not isinstance(minimum_expected_value, (int, float)):
        raise ValueError("minimum_expected_value must be a finite number")
    hurdle = float(minimum_expected_value)
    if not math.isfinite(hurdle) or hurdle < 0:
        raise ValueError("minimum_expected_value must be finite and non-negative")

    gates = {
        "model_not_calibrated": model_calibrated is True,
        "market_mapping_not_verified": market_mapping_verified is True,
        "settlement_rules_not_verified": settlement_verified is True,
        "bookmaker_availability_not_verified": bookmaker_availability_verified is True,
        "quote_not_fresh": quote_freshness == "fresh",
    }
    blocked = [reason for reason, passed in gates.items() if not passed]
    break_even = 1.0 / odds
    point_ev = p * odds - 1.0
    lower_ev = lower * odds - 1.0
    upper_ev = upper * odds - 1.0
    fair_odds = 1.0 / p if p > 0 else None

    if blocked:
        status = "abstain"
        decision = "not_assessable"
    elif lower_ev <= hurdle:
        status = "no_robust_value"
        decision = "do_not_qualify"
    else:
        status = "value_candidate"
        decision = "eligible_for_independent_review"

    return {
        "status": status,
        "decision": decision,
        "model_probability": p,
        "probability_interval": {"lower": lower, "upper": upper},
        "decimal_odds": odds,
        "break_even_probability": break_even,
        "fair_odds_from_model": fair_odds,
        "expected_value_per_unit_stake": point_ev,
        "expected_value_interval": {"lower": lower_ev, "upper": upper_ev},
        "conservative_edge": lower_ev,
        "minimum_expected_value_hurdle": hurdle,
        "blocking_reasons": blocked,
        "passed_gates": [name for name, passed in gates.items() if passed],
        "limitations": [
            "The supplied model probability and interval are not independently validated by this function.",
            "A value candidate is not a prediction guarantee or an instruction to stake.",
            "Expected value is only as reliable as probability calibration, market identity and settlement evidence.",
            "The calculation excludes taxes, fees, limits, execution delay and price movement after capture.",
            "The lower probability bound is a conservative gate, not a formal guarantee of realised returns.",
        ],
    }
