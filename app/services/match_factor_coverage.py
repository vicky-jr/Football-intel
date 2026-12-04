"""Auditable completeness assessment for event-context research.

This service does not predict outcomes. It makes missing, uncertain and
unsupported match-context research visible before downstream analysis.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any


# Broad discovery domains. Sport-specific packs can extend this catalogue;
# these labels are coverage prompts, not a claim that every factor applies.
BASE_FACTOR_DOMAINS = (
    "coaching_and_staff",
    "squad_availability_and_fitness",
    "player_form_and_matchups",
    "team_tactics_and_style",
    "morale_and_team_environment",
    "motivation_and_competition_context",
    "referees_and_officiating",
    "weather_and_environment",
    "venue_pitch_and_equipment",
    "travel_rest_and_fatigue",
    "historical_and_statistical_performance",
    "external_events_and_disruptions",
    "market_and_bookmaker_context",
)
SPORT_FACTOR_DOMAINS = {
    "football": ("set_pieces_and_aerial_matchups", "goalkeeper_and_defensive_structure"),
    "basketball": ("rotation_and_minutes", "pace_and_shot_profile", "foul_trouble_and_matchups"),
    "tennis": ("surface_and_court_conditions", "serve_return_matchups", "player_physical_condition"),
    "cricket": ("pitch_and_toss", "innings_and_weather_conditions", "bowling_workload_and_batting_order"),
    "baseball": ("starting_pitcher_and_bullpen", "batting_order_and_park_factors"),
    "hockey": ("goalie_and_line_combinations", "special_teams_and_penalty_context"),
}
VALID_STATUSES = {"verified", "provisional", "disputed", "unavailable", "not_applicable"}


def _time(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a timezone-aware ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be a timezone-aware ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def assess_factor_coverage(
    *,
    sport: str,
    as_of: str,
    event_start: str,
    observations: list[dict[str, Any]],
    additional_domains: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    """Assess domain coverage using only evidence available at the as-of time.

    An explicit unavailable/not_applicable record is different from an
    uninvestigated domain. Verified records require source provenance.
    """
    if not isinstance(sport, str) or not sport.strip():
        raise ValueError("sport is required")
    cutoff = _time(as_of, "as_of")
    kickoff = _time(event_start, "event_start")
    if cutoff > kickoff:
        raise ValueError("as_of cannot be after event_start")
    if not isinstance(observations, list):
        raise ValueError("observations must be a list")

    sport_key = sport.strip().lower()
    if not isinstance(additional_domains, (list, tuple)):
        raise ValueError("additional_domains must be a list or tuple of non-empty strings")
    if any(not isinstance(domain, str) or not domain.strip() for domain in additional_domains):
        raise ValueError("additional_domains must contain non-empty strings")
    required = list(dict.fromkeys(
        BASE_FACTOR_DOMAINS
        + SPORT_FACTOR_DOMAINS.get(sport_key, ())
        + tuple(domain.strip() for domain in additional_domains)
    ))

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    seen_ids: set[str] = set()
    for index, item in enumerate(observations):
        if not isinstance(item, dict):
            raise ValueError(f"observations[{index}] must be an object")
        factor_id = item.get("factor_id")
        domain = item.get("domain")
        status = item.get("status")
        if not isinstance(factor_id, str) or not factor_id.strip():
            raise ValueError(f"observations[{index}].factor_id is required")
        if factor_id in seen_ids:
            raise ValueError(f"duplicate factor_id: {factor_id}")
        seen_ids.add(factor_id)
        if not isinstance(domain, str) or not domain.strip():
            raise ValueError(f"observations[{index}].domain is required")
        if status not in VALID_STATUSES:
            raise ValueError(f"observations[{index}].status must be one of {sorted(VALID_STATUSES)}")
        observed_at = _time(item.get("observed_at"), f"observations[{index}].observed_at")
        retrieved_at = _time(item.get("retrieved_at"), f"observations[{index}].retrieved_at")
        if observed_at > cutoff or retrieved_at > cutoff:
            raise ValueError("factor evidence cannot be observed or retrieved after as_of")
        source_id = item.get("source_id")
        reason = item.get("reason")
        if status in {"verified", "provisional", "disputed"} and (
            not isinstance(source_id, str) or not source_id.strip()
        ):
            raise ValueError(f"{status} observations require source_id")
        if status in {"unavailable", "not_applicable"} and (
            not isinstance(reason, str) or not reason.strip()
        ):
            raise ValueError(f"{status} observations require an explanatory reason")
        grouped[domain.strip()].append({
            "factor_id": factor_id,
            "status": status,
            "source_id": source_id,
            "observed_at": observed_at.isoformat(),
            "retrieved_at": retrieved_at.isoformat(),
            "affected_markets": item.get("affected_markets", []),
            "impact_hypothesis": item.get("impact_hypothesis"),
            "reason": reason,
        })

    def classify(records: list[dict[str, Any]]) -> str:
        statuses = {record["status"] for record in records}
        if not records:
            return "not_investigated"
        if "disputed" in statuses:
            return "disputed"
        if "provisional" in statuses:
            return "provisional"
        if "verified" in statuses:
            return "evidence_found"
        if statuses == {"not_applicable"}:
            return "not_applicable"
        return "investigated_unavailable"

    domains = []
    counts = defaultdict(int)
    for domain in required:
        records = grouped.pop(domain, [])
        state = classify(records)
        counts[state] += 1
        domains.append({"domain": domain, "coverage_status": state, "observations": records})

    # Newly discovered domains are retained and assessed by the same evidence
    # rules as catalogue domains; disputed or provisional discoveries block
    # downstream readiness rather than being hidden behind a generic label.
    for domain, records in sorted(grouped.items()):
        state = classify(records)
        counts[state] += 1
        domains.append({
            "domain": domain,
            "coverage_status": state,
            "discovered_during_research": True,
            "observations": records,
        })

    missing = [row["domain"] for row in domains if row["coverage_status"] == "not_investigated"]
    unresolved = [
        row["domain"] for row in domains
        if row["coverage_status"] in {"disputed", "provisional", "investigated_unavailable"}
    ]
    return {
        "sport": sport_key,
        "as_of": cutoff.isoformat(),
        "event_start": kickoff.isoformat(),
        "required_domain_count": len(required),
        "discovered_additional_domain_count": sum(
            row.get("discovered_during_research") is True for row in domains
        ),
        "investigated_domain_count": sum(
            row["coverage_status"] != "not_investigated" for row in domains
        ),
        "missing_domains": missing,
        "unresolved_domains": unresolved,
        "coverage_counts": dict(sorted(counts.items())),
        "coverage_status": "incomplete" if missing or unresolved else "reviewed_with_documented_exclusions",
        "domains": domains,
        "limitations": [
            "Coverage records do not prove that every conceivable factor has been discovered.",
            "A factor's presence does not establish causal impact or predictive value.",
            "Impact hypotheses require market-specific testing and out-of-sample validation.",
            "Only information available by the as-of timestamp may be used in a forecast.",
        ],
    }
