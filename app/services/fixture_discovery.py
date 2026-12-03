"""Fixture discovery from locally stored provider events and market snapshots.

This module ranks candidates for user correction. It does not create canonical event
links, infer missing provider data, or automatically confirm any candidate.
"""
from __future__ import annotations

from datetime import datetime, timezone
from difflib import SequenceMatcher
import re
from typing import Any

from app.services.event_matching import normalize_label
from app.services.market_data_quality import stored_snapshot_quality

_EVENT_SPLIT = re.compile(r"\s+(?:vs?\.?|v\.?)\s+|\s+[–—-]\s+", re.IGNORECASE)


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _similarity(left: str | None, right: str | None) -> float:
    a, b = normalize_label(left), normalize_label(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def _query_participants(description: str) -> tuple[str | None, str | None]:
    pieces = _EVENT_SPLIT.split(description.strip(), maxsplit=1)
    if len(pieces) == 2 and all(piece.strip() for piece in pieces):
        return pieces[0].strip(), pieces[1].strip()
    return None, None


def _event_participants(event: dict[str, Any]) -> tuple[str | None, str | None]:
    raw = event.get("raw") if isinstance(event.get("raw"), dict) else {}
    sport_event = raw.get("sport_event") if isinstance(raw.get("sport_event"), dict) else {}
    competitors = sport_event.get("competitors") or raw.get("competitors") or []
    if isinstance(competitors, list):
        home = next((
            str(item.get("name")) for item in competitors
            if isinstance(item, dict) and str(item.get("qualifier", "")).casefold() == "home"
            and item.get("name")
        ), None)
        away = next((
            str(item.get("name")) for item in competitors
            if isinstance(item, dict) and str(item.get("qualifier", "")).casefold() == "away"
            and item.get("name")
        ), None)
        if home and away:
            return home, away
    for home_key, away_key in (("home", "away"), ("home_team", "away_team")):
        home, away = raw.get(home_key), raw.get(away_key)
        if isinstance(home, dict):
            home = home.get("name")
        if isinstance(away, dict):
            away = away.get("name")
        if isinstance(home, str) and isinstance(away, str) and home.strip() and away.strip():
            return home.strip(), away.strip()
    return _query_participants(str(event.get("name") or ""))


def _market_summary(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    output = []
    for market in snapshot.get("markets", [])[:100]:
        if not isinstance(market, dict):
            continue
        selections = []
        for selection in (market.get("selections") or [])[:100]:
            if not isinstance(selection, dict):
                continue
            price = selection.get("odds_decimal")
            if isinstance(price, bool) or not isinstance(price, (int, float)):
                price = None
            selections.append({
                "source_selection_id": selection.get("source_selection_id"),
                "name": selection.get("name"),
                "odds_decimal": price,
            })
        output.append({
            "source_market_id": market.get("source_market_id"),
            "name": market.get("name"),
            "period": market.get("period"),
            "line": market.get("line"),
            "status": market.get("status"),
            "source_book_id": market.get("source_book_id"),
            "source_book_name": market.get("source_book_name"),
            "classified": bool(market.get("classified", False)),
            "selections": selections,
        })
    return output


def search_stored_fixture_candidates(
    *,
    store: Any,
    event_description: str,
    sport: str | None = None,
    competition: str | None = None,
    start_time: str | None = None,
    providers: list[str] | None = None,
    limit: int = 10,
    minimum_score: float = 0.35,
    max_snapshot_age_seconds: int = 900,
    now: datetime | None = None,
) -> dict[str, Any]:
    if not isinstance(event_description, str) or not event_description.strip():
        raise ValueError("event_description is required")
    description = event_description.strip()
    if len(description) > 300:
        raise ValueError("event_description must not exceed 300 characters")
    if sport is not None and (not isinstance(sport, str) or not sport.strip()):
        raise ValueError("sport must be non-empty text")
    if competition is not None and (not isinstance(competition, str) or not competition.strip()):
        raise ValueError("competition must be non-empty text")
    requested_start = _timestamp(start_time) if start_time is not None else None
    if start_time is not None and requested_start is None:
        raise ValueError("start_time must be an ISO-8601 timestamp with timezone")
    if not 1 <= limit <= 50:
        raise ValueError("limit must be between 1 and 50")
    if not 0 <= minimum_score <= 1:
        raise ValueError("minimum_score must be between 0 and 1")
    if isinstance(max_snapshot_age_seconds, bool) or not 30 <= max_snapshot_age_seconds <= 86400:
        raise ValueError("max_snapshot_age_seconds must be between 30 and 86400")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now must include a timezone")
    current = current.astimezone(timezone.utc)

    home_query, away_query = _query_participants(description)
    records = store.fixture_candidates(providers=providers, sport=sport, limit=20000)
    ranked = []
    quality_excluded_count = 0
    for event in records:
        home, away = _event_participants(event)
        if sport and normalize_label(event.get("sport")) != normalize_label(sport):
            continue
        if home_query and away_query and home and away:
            direct = (_similarity(home_query, home) + _similarity(away_query, away)) / 2
            swapped = (_similarity(home_query, away) + _similarity(away_query, home)) / 2
            participants = max(direct, swapped)
            reversed_sides = swapped > direct
        else:
            participants = _similarity(description, str(event.get("name") or ""))
            reversed_sides = False

        components: dict[str, Any] = {
            "participant_similarity": round(participants, 4),
            "reversed_home_away": reversed_sides,
        }
        weighted = [(participants, 0.80)]
        if competition:
            competition_score = _similarity(competition, event.get("competition"))
            components["competition_similarity"] = round(competition_score, 4)
            weighted.append((competition_score, 0.15))
        if requested_start is not None:
            candidate_start = _timestamp(event.get("start_time"))
            if candidate_start is None:
                time_score = 0.0
                delta_minutes = None
            else:
                delta_minutes = abs((candidate_start - requested_start).total_seconds()) / 60
                time_score = max(0.0, 1.0 - delta_minutes / 180)
            components["kickoff_similarity"] = round(time_score, 4)
            components["kickoff_delta_minutes"] = round(delta_minutes, 1) if delta_minutes is not None else None
            weighted.append((time_score, 0.20))
        total_weight = sum(weight for _, weight in weighted)
        score = sum(value * weight for value, weight in weighted) / total_weight
        if score < minimum_score:
            continue

        latest = event.get("latest_snapshot") if isinstance(event.get("latest_snapshot"), dict) else {}
        quality = stored_snapshot_quality(store, latest, str(event.get("source_event_id") or ""))
        if not quality.get("safe_for_downstream_processing"):
            quality_excluded_count += 1
            continue
        captured = _timestamp(latest.get("captured_at"))
        age = max(0.0, (current - captured).total_seconds()) if captured else None
        freshness = (
            "unknown" if age is None
            else "fresh" if age <= max_snapshot_age_seconds
            else "stale"
        )
        strength = "strong" if score >= 0.92 else "plausible" if score >= 0.72 else "weak"
        ranked.append({
            "match_score": round(score, 4),
            "match_strength": strength,
            "status": "requires_user_confirmation",
            "components": components,
            "event": {
                "provider": event.get("provider"),
                "source_event_id": event.get("source_event_id"),
                "sport": event.get("sport"),
                "competition": event.get("competition"),
                "name": event.get("name"),
                "home": home,
                "away": away,
                "start_time": event.get("start_time"),
                "event_status": event.get("status"),
            },
            "market_evidence": {
                "snapshot_id": latest.get("snapshot_id"),
                "scan_id": latest.get("scan_id"),
                "captured_at": latest.get("captured_at"),
                "snapshot_count": latest.get("snapshot_count", 0),
                "age_seconds": round(age) if age is not None else None,
                "freshness": freshness,
                "quality_audit": quality,
                "markets": _market_summary(latest),
            },
        })
    ranked.sort(key=lambda item: (
        -item["match_score"],
        item["market_evidence"]["freshness"] != "fresh",
        str(item["event"].get("start_time") or ""),
    ))
    candidates = ranked[:limit]
    return {
        "status": "candidates_found" if candidates else "no_stored_fixture_candidates",
        "query": {
            "event_description": description,
            "sport": sport,
            "competition": competition,
            "start_time": start_time,
            "provider_filter": providers,
            "minimum_score": minimum_score,
        },
        "candidate_count": len(candidates),
        "quality_excluded_count": quality_excluded_count,
        "candidates": candidates,
        "confirmation_policy": "No candidate is automatically confirmed or linked. User confirmation and verified event/market/selection mappings are still required.",
        "data_scope": "Only provider events with locally persisted market snapshots and a recorded quality-pass audit are searched; this is not a global live fixture catalogue.",
        "next_step": (
            "Review the event and market evidence, select the intended provider event, then confirm provider-native market and selection IDs."
            if candidates else
            "No matching fixture with stored market snapshots was found. Run an authorised provider scan or try another query; no event has been invented."
        ),
    }
