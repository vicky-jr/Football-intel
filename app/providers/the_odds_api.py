"""The Odds API v4 read-only market data adapter.

Free-tier odds requests consume monthly credits (one per selected market per
bookmaker region). The adapter makes no requests on import or app startup.
Sports-catalogue discovery is quota-free; actual odds collection is opt-in.
"""
from __future__ import annotations

import os
import re
from datetime import date as date_type, datetime, time, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.providers.base import ProviderEvent, ProviderMarket, ProviderSelection


DEFAULT_BASE_URL = "https://api.the-odds-api.com"
DEFAULT_REGIONS = ("eu",)
DEFAULT_MARKETS = ("h2h",)
SUPPORTED_REGIONS = frozenset({"us", "us2", "us_dfs", "us_ex", "uk", "au", "ca", "eu", "fr", "se", "fi"})
FEATURED_MARKETS = frozenset({"h2h", "spreads", "totals", "outrights"})
_SPORT_KEY_RE = re.compile(r"^[A-Za-z0-9_]{1,120}$")


class TheOddsAPIClient:
    """Server-side v4 client authenticated using the documented x-api-key header."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        key = api_key or os.getenv("THE_ODDS_API_KEY")
        if not isinstance(key, str) or not key.strip():
            raise RuntimeError("THE_ODDS_API_KEY is not configured")
        parsed_base = urlsplit(base_url)
        if (
            parsed_base.scheme != "https"
            or parsed_base.netloc != "api.the-odds-api.com"
            or parsed_base.path not in {"", "/"}
            or parsed_base.query
            or parsed_base.fragment
        ):
            raise ValueError("base_url must be exactly https://api.the-odds-api.com")
        self.last_response_metadata: dict[str, Any] = {}
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={
                "x-api-key": key.strip(),
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
            },
            timeout=timeout,
            transport=transport,
        )

    async def get_json(
        self,
        path: str,
        params: dict[str, Any] | None = None,
    ) -> Any:
        parsed = urlsplit(path)
        if (
            parsed.scheme or parsed.netloc or parsed.path.startswith("/")
            or any(segment == ".." for segment in parsed.path.split("/"))
            or not parsed.path
        ):
            raise ValueError("path must be a safe relative API path")
        response = await self._client.get(path, params=params)
        response.raise_for_status()
        self.last_response_metadata = {
            "requests_remaining": _header_int(response.headers, "x-requests-remaining"),
            "requests_used": _header_int(response.headers, "x-requests-used"),
            "requests_last": _header_int(response.headers, "x-requests-last"),
            "quota_reset": response.headers.get("x-requests-reset"),
        }
        try:
            body = response.json()
        except ValueError as exc:
            raise ValueError("The Odds API returned a non-JSON response") from exc
        if not isinstance(body, (dict, list)):
            raise ValueError("The Odds API response must be a JSON object or array")
        return body

    async def list_sports(self, *, include_inactive: bool = False) -> list[dict[str, Any]]:
        """List sports from the documented zero-quota catalogue endpoint."""
        payload = await self.get_json(
            "v4/sports/",
            {"all": "true"} if include_inactive else None,
        )
        if not isinstance(payload, list):
            raise ValueError("The Odds API sports response must be an array")
        return [item for item in payload if isinstance(item, dict)]

    async def get_odds(
        self,
        sport_key: str,
        *,
        regions: tuple[str, ...],
        markets: tuple[str, ...],
        commence_from: str,
        commence_to: str,
    ) -> list[dict[str, Any]]:
        if not _SPORT_KEY_RE.fullmatch(sport_key):
            raise ValueError("invalid sport key")
        payload = await self.get_json(
            f"v4/sports/{sport_key}/odds/",
            {
                "regions": ",".join(regions),
                "markets": ",".join(markets),
                "oddsFormat": "decimal",
                "dateFormat": "iso",
                "commenceTimeFrom": commence_from,
                "commenceTimeTo": commence_to,
                "includeSids": "true",
                "includeBetLimits": "true",
            },
        )
        if not isinstance(payload, list):
            raise ValueError("The Odds API odds response must be an array")
        return [item for item in payload if isinstance(item, dict)]

    async def close(self) -> None:
        await self._client.aclose()


def _header_int(headers: httpx.Headers, name: str) -> int | None:
    raw = headers.get(name)
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _normalise_csv(values: str | tuple[str, ...] | list[str], *, label: str) -> tuple[str, ...]:
    raw = values.split(",") if isinstance(values, str) else list(values)
    result = tuple(dict.fromkeys(str(item).strip().lower() for item in raw if str(item).strip()))
    if not result:
        raise ValueError(f"at least one {label} must be supplied")
    return result


class TheOddsAPIProvider:
    """One-region-set/market-set provider adapter over The Odds API v4.

    The v4 odds endpoint enumerates bookmakers inside returned event snapshots;
    it does not expose a standalone free bookmaker-catalogue endpoint. The
    ingestion orchestrator therefore records bookmaker identities actually
    observed inside the returned markets, rather than treating a web directory
    as proof of this API key's coverage.
    """

    provider_id = "the-odds-api-v4"

    def __init__(
        self,
        client: TheOddsAPIClient | None = None,
        *,
        api_key: str | None = None,
        regions: str | tuple[str, ...] | list[str] = DEFAULT_REGIONS,
        markets: str | tuple[str, ...] | list[str] = DEFAULT_MARKETS,
    ) -> None:
        self.regions = _normalise_csv(regions, label="bookmaker regions")
        self.markets = _normalise_csv(markets, label="featured markets")
        unsupported_regions = set(self.regions) - SUPPORTED_REGIONS
        if unsupported_regions:
            raise ValueError(
                "unsupported bookmaker region(s): " + ", ".join(sorted(unsupported_regions))
            )
        unsupported_markets = set(self.markets) - FEATURED_MARKETS
        if unsupported_markets:
            raise ValueError(
                "unsupported featured market(s): " + ", ".join(sorted(unsupported_markets))
            )
        self.client = client or TheOddsAPIClient(api_key=api_key)
        self._sports_cache: list[dict[str, Any]] | None = None
        self._sports_by_key: dict[str, dict[str, Any]] = {}
        self._odds_by_event: dict[str, dict[str, Any]] = {}
        self._events_cache: dict[tuple[str, str], list[ProviderEvent]] = {}
        self.observed_books: dict[str, dict[str, Any]] = {}
        self.last_scan_quota: dict[str, Any] = {}

    @property
    def estimated_credits_per_sport_scan(self) -> int:
        """Official quota cost: number of featured markets × bookmaker regions."""
        return len(self.markets) * len(self.regions)

    async def list_books(self) -> list[dict[str, Any]]:
        # v4 exposes bookmaker identities inside odds responses, not from a
        # standalone bookmaker list endpoint. Observed IDs are harvested from
        # returned event snapshots and persisted by the generic ingestion layer.
        return []

    async def list_sports(self) -> list[dict[str, Any]]:
        if self._sports_cache is None:
            rows = await self.client.list_sports()
            self._sports_cache = rows
            self._sports_by_key = {
                str(row["key"]): row
                for row in rows
                if isinstance(row.get("key"), str) and row["key"].strip()
            }
        return [
            {
                "id": key,
                "name": str(row.get("title") or key),
                "group": row.get("group"),
                "description": row.get("description"),
                "active": row.get("active"),
                "has_outrights": row.get("has_outrights"),
            }
            for key, row in sorted(self._sports_by_key.items())
        ]

    async def list_competitions(self, sport_id: str) -> list[dict[str, Any]]:
        await self.list_sports()
        sport = self._sports_by_key.get(str(sport_id))
        if sport is None:
            return []
        # This API's sport key is itself the collection scope (league/tournament).
        return [{
            "id": str(sport_id),
            "name": str(sport.get("title") or sport_id),
            "sport_key": str(sport_id),
            "group": sport.get("group"),
            "markets": True,
        }]

    @staticmethod
    def _date_window(scan_date: str) -> tuple[str, str]:
        try:
            day = date_type.fromisoformat(scan_date)
        except (TypeError, ValueError) as exc:
            raise ValueError("scan_date must be YYYY-MM-DD") from exc
        start = datetime.combine(day, time.min, tzinfo=timezone.utc)
        end = start + timedelta(days=1) - timedelta(seconds=1)
        return (
            start.isoformat(timespec="seconds").replace("+00:00", "Z"),
            end.isoformat(timespec="seconds").replace("+00:00", "Z"),
        )

    async def list_events(self, competition_id: str, date: str) -> list[ProviderEvent]:
        cache_key = (str(competition_id), date)
        if cache_key in self._events_cache:
            return list(self._events_cache[cache_key])

        commence_from, commence_to = self._date_window(date)
        await self.list_sports()
        sport = self._sports_by_key.get(str(competition_id))
        if sport is None:
            raise KeyError(f"sport key was not present in The Odds API catalogue: {competition_id}")

        raw_events = await self.client.get_odds(
            str(competition_id),
            regions=self.regions,
            markets=self.markets,
            commence_from=commence_from,
            commence_to=commence_to,
        )
        self.last_scan_quota = dict(self.client.last_response_metadata)
        events: list[ProviderEvent] = []
        now = datetime.now(timezone.utc)
        for raw_event in raw_events:
            source_id = raw_event.get("id")
            if not isinstance(source_id, str) or not source_id.strip():
                continue
            self._odds_by_event[source_id] = raw_event
            start_time = raw_event.get("commence_time")
            parsed_start: datetime | None = None
            if isinstance(start_time, str):
                try:
                    parsed_start = datetime.fromisoformat(
                        start_time.replace("Z", "+00:00")
                    )
                    if parsed_start.tzinfo is None:
                        parsed_start = parsed_start.replace(tzinfo=timezone.utc)
                except ValueError:
                    parsed_start = None
            # The provider states this endpoint returns upcoming/live events only,
            # not completed events, and explicitly allows commencement time to
            # distinguish in-play. Never infer "completed" or "settled" here.
            event_status = (
                "in_play" if parsed_start is not None
                and parsed_start.astimezone(timezone.utc) < now
                else "scheduled" if parsed_start is not None
                else None
            )
            home = raw_event.get("home_team")
            away = raw_event.get("away_team")
            event_name = (
                f"{home} v {away}" if home and away
                else str(raw_event.get("name") or source_id)
            )
            events.append(
                ProviderEvent(
                    provider=self.provider_id,
                    source_event_id=source_id,
                    sport=str(sport.get("group") or raw_event.get("sport_title") or "unknown"),
                    competition=str(sport.get("title") or competition_id),
                    name=event_name,
                    start_time=start_time if isinstance(start_time, str) else None,
                    status=event_status,
                    raw={
                        "source": "the_odds_api_v4",
                        "sport_key": str(competition_id),
                        "sport_title": sport.get("title"),
                        "regions_requested": list(self.regions),
                        "markets_requested": list(self.markets),
                        "source_event": raw_event,
                    },
                )
            )
        self._events_cache[cache_key] = events
        return list(events)

    @staticmethod
    def _decimal_price(value: Any) -> float | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        price = float(value)
        return price if price > 1.0 else None

    async def get_event_markets(
        self,
        event: ProviderEvent,
        package: str,
    ) -> list[ProviderMarket]:
        if package not in {"default", "featured", "current"} and not package.startswith("featured:"):
            raise ValueError("The Odds API adapter supports the featured current-odds package")
        raw_event = self._odds_by_event.get(event.source_event_id)
        if raw_event is None:
            raise KeyError(
                f"event {event.source_event_id} was not in the current odds collection"
            )
        result: list[ProviderMarket] = []
        bookmakers = raw_event.get("bookmakers") or []
        if not isinstance(bookmakers, list):
            raise ValueError("The Odds API event bookmakers field must be an array")
        for bookmaker in bookmakers:
            if not isinstance(bookmaker, dict):
                continue
            book_key = bookmaker.get("key")
            book_title = bookmaker.get("title") or book_key
            if not isinstance(book_key, str) or not book_key.strip():
                continue
            self.observed_books[book_key] = {
                "id": book_key,
                "source_id": book_key,
                "name": str(book_title or book_key),
                "title": str(book_title or book_key),
                "region_scope": list(self.regions),
                "observed_in_event_id": event.source_event_id,
                "source": "the_odds_api_v4_odds_response",
            }
            markets = bookmaker.get("markets") or []
            if not isinstance(markets, list):
                continue
            for raw_market in markets:
                if not isinstance(raw_market, dict):
                    continue
                outcomes = raw_market.get("outcomes") or []
                if not isinstance(outcomes, list):
                    outcomes = []
                selections: list[ProviderSelection] = []
                points: set[float] = set()
                for outcome in outcomes:
                    if not isinstance(outcome, dict):
                        continue
                    point = outcome.get("point")
                    if isinstance(point, (int, float)) and not isinstance(point, bool):
                        points.add(float(point))
                    name = outcome.get("name")
                    if not isinstance(name, str) or not name.strip():
                        continue
                    sid = outcome.get("sid") or outcome.get("id")
                    description = outcome.get("description")
                    selections.append(
                        ProviderSelection(
                            source_selection_id=str(sid) if sid is not None else None,
                            name=name,
                            odds_decimal=self._decimal_price(outcome.get("price")),
                            participant=str(description) if description is not None else None,
                            raw=dict(outcome),
                        )
                    )
                result.append(
                    ProviderMarket(
                        provider=self.provider_id,
                        source_event_id=event.source_event_id,
                        source_market_id=(
                            str(raw_market["key"]) if raw_market.get("key") is not None else None
                        ),
                        name=str(raw_market.get("key") or "unknown_market"),
                        period=None,
                        line=next(iter(points)) if len(points) == 1 else None,
                        status=None,
                        selections=selections,
                        source_updated_at=(
                            str(raw_market["last_update"])
                            if raw_market.get("last_update") is not None else None
                        ),
                        raw={
                            "source": "the_odds_api_v4",
                            "regions_requested": list(self.regions),
                            "markets_requested": list(self.markets),
                            "bookmaker": dict(bookmaker),
                            "market": dict(raw_market),
                            "line_is_selection_specific": len(points) > 1,
                        },
                        classified=False,
                        source_book_id=book_key,
                        source_book_name=str(book_title or book_key),
                    )
                )
        return result

    async def close(self) -> None:
        await self.client.close()
