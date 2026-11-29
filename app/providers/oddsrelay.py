"""OddsRelay raw-odds adapter.

This is an opt-in read-only adapter for provider-authorised raw bookmaker odds.
Raw board requests consume account tokens; discovery and quote requests are free.
No network request is made merely by importing this module.
"""
from __future__ import annotations

import os
from datetime import date as date_type, datetime, time, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.providers.base import ProviderEvent, ProviderMarket, ProviderSelection


DEFAULT_BASE_URL = "https://api.oddsrelay.io"
DEFAULT_REGION = "ng"


class OddsRelayClient:
    """Small server-side client; credentials are only ever sent in headers."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        key = api_key or os.getenv("ODDSRELAY_API_KEY")
        if not key or not key.strip():
            raise RuntimeError("ODDSRELAY_API_KEY is not configured")
        parsed_base = urlsplit(base_url)
        if parsed_base.scheme not in {"https", "http"} or not parsed_base.netloc:
            raise ValueError("base_url must be an absolute HTTP(S) URL")
        self.last_page_state: dict[str, dict[str, Any]] = {}
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={
                "Authorization": "Bearer " + key.strip(),
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
            },
            timeout=timeout,
            transport=transport,
        )

    async def get_json(
        self, path: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        parsed = urlsplit(path)
        if (
            parsed.scheme or parsed.netloc or parsed.path.startswith("/")
            or any(segment == ".." for segment in parsed.path.split("/"))
            or not parsed.path
        ):
            raise ValueError("path must be a safe relative API path")
        response = await self._client.get(path, params=params)
        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise ValueError("OddsRelay returned a non-JSON response") from exc
        if not isinstance(payload, dict):
            raise ValueError("OddsRelay response must be a JSON object")
        return payload

    async def list_pages(
        self,
        path: str,
        params: dict[str, Any],
        *,
        max_pages: int = 1000,
        initial_cursor: str | None = None,
        allow_partial: bool = False,
    ) -> list[dict[str, Any]]:
        """Read cursor pages and expose deliberate page caps without hiding gaps."""
        if max_pages < 1:
            raise ValueError("max_pages must be positive")
        base_params = dict(params)
        cursor = initial_cursor
        seen_cursors: set[str] = {cursor} if cursor else set()
        rows: list[dict[str, Any]] = []
        for page_number in range(1, max_pages + 1):
            page_params = dict(base_params)
            if cursor:
                page_params["cursor"] = cursor
            payload = await self.get_json(path, page_params)
            data = payload.get("data")
            if not isinstance(data, list):
                raise ValueError(f"OddsRelay {path} response is missing a data list")
            rows.extend(item for item in data if isinstance(item, dict))
            meta = payload.get("meta") or {}
            if not isinstance(meta, dict):
                raise ValueError(f"OddsRelay {path} response has invalid metadata")
            next_cursor = meta.get("next_cursor")
            if next_cursor in (None, ""):
                self.last_page_state[path] = {
                    "complete": True, "pages_read": page_number, "next_cursor": None
                }
                return rows
            if not isinstance(next_cursor, str):
                raise ValueError(f"OddsRelay {path} next_cursor must be a string")
            if next_cursor in seen_cursors:
                raise RuntimeError(f"OddsRelay {path} returned a repeated cursor")
            seen_cursors.add(next_cursor)
            cursor = next_cursor

        self.last_page_state[path] = {
            "complete": False, "pages_read": max_pages, "next_cursor": cursor
        }
        if allow_partial:
            return rows
        raise RuntimeError(
            f"OddsRelay {path} exceeded the {max_pages}-page safety limit; "
            "resume from the returned next_cursor or increase max_pages"
        )

    async def close(self) -> None:
        await self._client.aclose()


class OddsRelayRawProvider:
    """Provider adapter for OddsRelay's raw bookmaker feed in one region.

    The adapter discovers catalogues for free. Event/market collection uses the
    paged raw board, which consumes tokens, and is only triggered by an explicit
    ingestion scan. The raw-only regions do not provide the matched bookmaker /
    exchange products; this adapter therefore preserves bookmaker raw prices only.
    """

    def __init__(
        self,
        client: OddsRelayClient | None = None,
        *,
        api_key: str | None = None,
        region: str = DEFAULT_REGION,
        page_size: int = 250,
        max_pages: int = 1000,
        page_cursor: str | None = None,
    ) -> None:
        normalized_region = region.strip().lower()
        if not normalized_region or not normalized_region.isalpha():
            raise ValueError("region must be a lowercase alphabetic region code")
        if not 1 <= page_size <= 250:
            raise ValueError("page_size must be between 1 and 250")
        if max_pages < 1:
            raise ValueError("max_pages must be positive")
        self.provider_id = f"oddsrelay-raw-{normalized_region}"
        self.region = normalized_region
        self.page_size = page_size
        self.max_pages = max_pages
        self.page_cursor = page_cursor
        self.last_raw_pagination_complete = True
        self.last_raw_next_cursor: str | None = None
        self.client = client or OddsRelayClient(api_key=api_key)
        self._sports_cache: list[dict[str, Any]] | None = None
        self._books_cache: list[dict[str, Any]] | None = None
        self._catalogue_by_group: dict[str, list[dict[str, Any]]] = {}
        self._catalogue_by_key: dict[str, dict[str, Any]] = {}
        self._events_by_id: dict[str, dict[str, Any]] = {}
        self.last_raw_meta: dict[str, Any] = {}

    async def list_books(self) -> list[dict[str, Any]]:
        if self._books_cache is None:
            self._books_cache = await self.client.list_pages(
                "v2/bookmakers", {"region": self.region}, max_pages=self.max_pages
            )
        # Keep the original provider fields; add the neutral ID/name aliases
        # expected by the common discovery inventory.
        result = []
        for row in self._books_cache:
            item = dict(row)
            key = row.get("key")
            if key:
                item.setdefault("id", str(key))
                item.setdefault("name", row.get("name") or row.get("title") or str(key))
            result.append(item)
        return result

    @staticmethod
    def _group_name(row: dict[str, Any]) -> str:
        value = row.get("group")
        if isinstance(value, str) and value.strip():
            return value.strip()
        # Some raw-only sport entries do not expose a separate group.
        key = row.get("key")
        return str(key or row.get("title") or "unknown")

    async def list_sports(self) -> list[dict[str, Any]]:
        if self._sports_cache is None:
            rows = await self.client.list_pages(
                "v2/sports", {"region": self.region}, max_pages=self.max_pages
            )
            self._sports_cache = rows
            by_group: dict[str, list[dict[str, Any]]] = {}
            by_key: dict[str, dict[str, Any]] = {}
            for row in rows:
                key = row.get("key")
                if not isinstance(key, str) or not key.strip():
                    continue
                group = self._group_name(row)
                by_group.setdefault(group, []).append(row)
                by_key[key] = row
            self._catalogue_by_group = by_group
            self._catalogue_by_key = by_key

        return [
            {"id": group, "name": group, "source": "oddsrelay"}
            for group in sorted(self._catalogue_by_group)
        ]

    async def list_competitions(self, sport_id: str) -> list[dict[str, Any]]:
        # OddsRelay's catalogue is grouped by sport, with one key per competition.
        await self.list_sports()
        rows = self._catalogue_by_group.get(str(sport_id), [])
        result: list[dict[str, Any]] = []
        for row in rows:
            key = row.get("key")
            if not isinstance(key, str) or not key.strip():
                continue
            item = dict(row)
            item["id"] = key
            item["name"] = row.get("title") or row.get("description") or key
            # In raw-only international regions, markets can be empty in this
            # discovery route even though raw event markets are available.
            item.pop("markets", None)
            result.append(item)
        return result

    @staticmethod
    def _utc_window(scan_date: str) -> tuple[str, str]:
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
        start, end = self._utc_window(date)
        params: dict[str, Any] = {
            "region": self.region,
            "sports": competition_id,
            "commenceTimeFrom": start,
            "commenceTimeTo": end,
            "inPlay": "include",
            "limit": self.page_size,
        }
        # This is the paid part of the integration: raw board pages are charged
        # against the supplier's token balance. This method is called only from
        # an explicitly initiated ingestion scan, never during app startup.
        events = await self.client.list_pages(
            "v2/odds/raw",
            params,
            max_pages=self.max_pages,
            initial_cursor=self.page_cursor,
            allow_partial=True,
        )
        page_state = self.client.last_page_state.get("v2/odds/raw", {})
        self.last_raw_pagination_complete = bool(page_state.get("complete", True))
        self.last_raw_next_cursor = page_state.get("next_cursor")
        result: list[ProviderEvent] = []
        for raw_event in events:
            source_id = raw_event.get("id")
            if not isinstance(source_id, str) or not source_id.strip():
                continue
            self._events_by_id[source_id] = raw_event
            start_time = raw_event.get("commence_time")
            if not isinstance(start_time, str):
                start_time = None
            home = raw_event.get("home_team")
            away = raw_event.get("away_team")
            if home and away:
                name = f"{home} v {away}"
            else:
                name = str(
                    raw_event.get("event_name")
                    or raw_event.get("venue")
                    or source_id
                )
            sport_key = str(raw_event.get("sport_key") or competition_id)
            catalogue = self._catalogue_by_key.get(competition_id) or {}
            sport_name = self._group_name(catalogue) if catalogue else str(
                raw_event.get("sport_title") or "unknown"
            )
            competition_name = (
                catalogue.get("title")
                or raw_event.get("sport_title")
                or raw_event.get("competition_key")
                or competition_id
            )
            result.append(
                ProviderEvent(
                    provider=self.provider_id,
                    source_event_id=source_id,
                    sport=sport_name,
                    competition=str(competition_name),
                    name=name,
                    start_time=start_time,
                    status="in_play" if raw_event.get("in_play") is True else None,
                    raw={
                        "source": "oddsrelay_raw",
                        "region": self.region,
                        "sport_key": sport_key,
                        "competition_key": raw_event.get("competition_key"),
                        "previous_ids": raw_event.get("previous_ids", []),
                        "in_play": raw_event.get("in_play"),
                        "source_event": raw_event,
                    },
                )
            )
        return result

    @staticmethod
    def _numeric_price(value: Any) -> float | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value) if value > 1 else None

    async def get_event_markets(
        self, event: ProviderEvent, package: str
    ) -> list[ProviderMarket]:
        if package not in {"default", "raw", "prematch", "live"}:
            raise ValueError("OddsRelay raw adapter supports only the raw odds package")
        raw_event = self._events_by_id.get(event.source_event_id)
        if raw_event is None:
            raise KeyError(
                f"event {event.source_event_id} was not present in the current raw-board scan"
            )
        result: list[ProviderMarket] = []
        bookmakers = raw_event.get("bookmakers") or []
        if not isinstance(bookmakers, list):
            raise ValueError("OddsRelay event bookmakers must be a list")
        for bookmaker in bookmakers:
            if not isinstance(bookmaker, dict):
                continue
            if bookmaker.get("region") not in (None, self.region):
                continue
            book_id = bookmaker.get("key")
            book_name = bookmaker.get("title") or book_id
            raw_markets = bookmaker.get("markets") or []
            if not isinstance(raw_markets, list):
                continue
            for raw_market in raw_markets:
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
                    raw_point = outcome.get("point")
                    if isinstance(raw_point, (int, float)) and not isinstance(raw_point, bool):
                        points.add(float(raw_point))
                    name = outcome.get("name")
                    if not isinstance(name, str):
                        continue
                    selections.append(
                        ProviderSelection(
                            source_selection_id=None,
                            name=name,
                            odds_decimal=self._numeric_price(outcome.get("price")),
                            participant=(
                                str(outcome["description"])
                                if outcome.get("description") is not None else None
                            ),
                            raw=dict(outcome),
                        )
                    )
                line: str | float | None = next(iter(points)) if len(points) == 1 else None
                result.append(
                    ProviderMarket(
                        provider=self.provider_id,
                        source_event_id=event.source_event_id,
                        source_market_id=(
                            str(raw_market["key"])
                            if raw_market.get("key") is not None else None
                        ),
                        name=str(raw_market.get("key") or "unknown_market"),
                        period=None,
                        line=line,
                        status=None,
                        selections=selections,
                        source_updated_at=(
                            str(raw_market["last_update"])
                            if raw_market.get("last_update") is not None else None
                        ),
                        raw={
                            "source": "oddsrelay_raw",
                            "region": self.region,
                            "bookmaker": dict(bookmaker),
                            "market": dict(raw_market),
                            "line_is_selection_specific": len(points) > 1,
                        },
                        classified=False,
                        source_book_id=str(book_id) if book_id is not None else None,
                        source_book_name=str(book_name) if book_name is not None else None,
                    )
                )
        return result

    async def quote_raw(
        self,
        competition_id: str,
        scan_date: str,
        *,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Free cost quote for one competition/date/page raw-board request."""
        start, end = self._utc_window(scan_date)
        params: dict[str, Any] = {
            "region": self.region,
            "sports": competition_id,
            "commenceTimeFrom": start,
            "commenceTimeTo": end,
            "inPlay": "include",
            "limit": self.page_size,
            "quote": "true",
        }
        if cursor:
            params["cursor"] = cursor
        return await self.client.get_json("v2/odds/raw", params)

    async def get_usage(self) -> dict[str, Any]:
        """Read free account usage/scope metadata without fetching odds."""
        return await self.client.get_json("v2/usage")

    async def get_regions(self) -> dict[str, Any]:
        """Read free region metadata without fetching odds."""
        return await self.client.get_json("v2/regions")

    async def get_coverage(self) -> dict[str, Any]:
        """Read this key's free bookmaker/sport coverage for the selected region."""
        return await self.client.get_json("v2/coverage", {"region": self.region})

    async def close(self) -> None:
        await self.client.close()
