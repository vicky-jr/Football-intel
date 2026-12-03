# Bookmaker data access research and integration plan

**Research checked:** 29 November 2026  
**Purpose:** Establish realistic, authorised routes for Football Intel to read bookmaker odds/markets globally and in Nigeria, while keeping development costs near zero.

This is an access assessment, not a claim that any external account, licence, API key or live connection has been obtained. Commercial and regional entitlements must be confirmed with each supplier before launch.

## Current Football Intel state

- The persistent bookmaker directory contains 25 discovery candidates. Seed presence is not proof of access or permission.
- Seeded directory entries default to `not_connected`, `not_verified`, `access_method=none` and `terms_review_status=not_reviewed`.
- The Sportradar Odds Comparison v2 Prematch adapter, access-check script and optional GitHub Actions workflow are implemented.
- No verified Sportradar API key or successful authenticated live scan is recorded in the repository.
- OddsRelay raw-board and The Odds API v4 adapters, bounded collection scripts and free account-access checks are implemented and covered by mocked tests. Neither has completed a live authenticated scan.
- No direct bookmaker adapter has been verified for 1xBet, PariPesa, Bet9ja, SportyBet or other seeded operators.
- No bookmaker credentials should be placed in GitHub source, browser code or chat. Secrets belong in server/deployment secret storage.

## Access routes evaluated

| Route | What it can provide | Access and cost position | Football Intel decision |
|---|---|---|---|
| **Sportradar Odds Comparison v2 / OC Core** | Prematch, player props, futures and live-odds packages; OC Core is documented as 140+ global bookmakers and 30+ sports. | OC Core must be enabled by Sportradar Support on the API key. The Books feed and actual responses define the account's bookmaker coverage. Public docs do not establish a free production entitlement or pricing for our use case. | **Primary global-feed candidate.** Existing Prematch adapter is ready for an authenticated access check. Ask for trial, Nigeria/Africa bookmaker list, packages, quotas, price and display/storage rights. Do not assume OC Core from a successful trial key. |
| **OddsRelay Nigeria** | Its current Nigeria coverage page lists 10 bookmakers: BangBet, Betway, football.com, Fortebet, LiveScore Bet Nigeria, Mozzartbet, MSport, NaijaBet, NairaBet and SportyBet. It states Nigeria has raw odds, historical odds, in-play prices and event state, but no matched products or exchanges. | Its free plan is advertised as a 14-day, 50,000-token trial with no card. Its Terms say businesses need an Enterprise Order for in-house business use or to serve other people; free/trial access can be used to evaluate first. | **Best Nigeria-focused evaluation candidate.** A read-only raw-board adapter, cursor pagination, quota estimate and free access check are implemented. Obtain a trial key and verify the exact account scope first. The free trial is for evaluation, not an assumed launch licence; confirm business/production terms in writing before serving end users. |
| **The Odds API v4** | Its documented region catalogue includes US, US2, UK, AU, CA, EU, FR, SE, FI, plus separate US DFS and exchange groupings. The EU bookmaker list includes 1xBet. No Nigeria/Africa region appears in the public region list. | The official homepage currently advertises a free Starter tier with 500 credits/month, all sports, most bookmakers and all available betting markets; paid tiers add historical odds. Sports catalogue discovery costs zero credits. Current odds queries cost 1 credit per requested market per bookmaker region. The provider's v4 terms allow storing data, using it in commercial website/mobile UI, derived metrics and model training, but prohibit reselling raw feed data as a competing product. | **Supplementary international source**, not a Nigeria solution. The v4 adapter and quota-aware collector are implemented with one sport per request, default one region + h2h, explicit quota consent and a per-run ceiling. It still requires a user-owned key and a live access check. Do not treat a response as complete coverage of every market offered by each bookmaker. |
| **Betfair Exchange API** | Exchange navigation, odds, volumes and account functions; it is not the Betfair Sportsbook API. | Developer docs state a Betfair account, App Key and session token are required. Delayed key is available for development/testing. The personal live key requires KYC and a £499 one-off activation fee. Betfair says read-only Sportsbook API access is only for licensed affiliate partners. | **Do not budget for a live personal key now.** Delayed data can be considered for API integration tests where account eligibility permits; this is not a replacement for sportsbook feeds. |
| **Pinnacle bespoke API** | Individualised pre-match and in-play odds, with configurable sports, latency and call rates. | Access is application-based; region and use case are reviewed individually. Pricing varies with coverage and latency. | **Partnership enquiry later.** Do not assume an API key or free tier. |
| **Direct operator feeds** | Potentially the deepest bookmaker-native markets, bookmaker-hosted games, account-specific offers and exact native settlement. | Must be obtained from each operator through a documented public API or express written partner/data permission. A public website or an undocumented mobile/web endpoint is not equivalent to an authorised API. | **Target for gaps.** Seek direct agreements for priority operators not covered adequately by aggregators, especially 1xBet, PariPesa and Bet9ja. Do not reverse-engineer private endpoints or bypass login/region/bot controls. |

## The Odds API v4 — free-tier fit and limits

The API's /v4/sports catalogue is documented as quota-free and returns the current sport keys. The API key can be supplied through the x-api-key request header. An odds query costs:

credits = number of requested featured markets × number of bookmaker regions

The adapter therefore uses one sport key, one date window, a default region of eu and a default market of h2h (estimated cost: 1 credit). More regions or markets increase the estimate before the call. It checks the response's x-requests-remaining header, refuses collection if the remaining balance is unknown or too low, and requires explicit command-line quota confirmation plus a per-run ceiling. It does not poll automatically.

The v4 odds response contains bookmaker identities inside each event's returned odds. The adapter records only the IDs/names actually observed in returned snapshots; it does not claim a full bookmaker catalogue from the marketing directory. The bulk odds endpoint returns the selected featured-market keys. Non-featured markets (including many player props and alternate/period markets) require separate event-level requests and are often restricted to US sports/selected bookmakers. The free plan has no historical odds snapshots. A request returning no events is documented as not charged, but Football Intel still budgets conservatively using the specified markets and regions.

This feed is useful as supplementary international comparison evidence. It must not be presented as Nigeria bookmaker access: Nigeria is not among the currently listed regions. In the public EU region the provider lists 1xBet, but this is only a candidate identity/source in that region; it does not establish access to the user's Nigerian 1xBet product or identical market/settlement coverage.

## Priority Nigeria coverage gap

The OddsRelay Nigeria catalogue is a useful currently documented starting point, but its published list does **not** include 1xBet, PariPesa or Bet9ja. Sportradar's actual Nigerian coverage remains unknown until an entitled key returns its live Books and event-market feeds. These three requested operators must remain marked unknown/not observed—not unavailable and not connected—until a supplier or the operators confirm access.

For SportyBet, publicly accessible third-party material describes undocumented website/mobile endpoints, but that is not a supported public developer API. Do not use such endpoints as a production integration without express authorisation from SportyBet.

## Recommended execution sequence

1. **Secure a low-cost global-feed trial:** create/obtain a Sportradar Odds Comparison key, ask Support whether OC Core can be enabled for trial, and request the Nigeria/Africa bookmaker/market coverage matrix plus permitted storage/display use.
2. **Evaluate the Nigeria feed:** obtain an OddsRelay trial key, store it as a secret, run the existing free account-scope check, and then use the adapter quote command before any raw-board request. Confirm the Enterprise terms and permitted non-commercial evaluation scope. Do not expose trial data to end users or use it as the production app feed unless the supplier grants that use in writing.
3. **Connect an international comparison source:** add a user-owned The Odds API key to server secrets, run the existing access check, use the free /sports endpoint for quota-free catalogue discovery, then explicitly scope any current-odds request to one sport, the minimum useful region/market set and a declared credit ceiling. Do not schedule polling until quotas and operational costs are understood.
4. **Connect the Nigeria source end-to-end:** run OddsRelay discovery/account-scope checks first; only execute raw-board requests after supplier terms and an exact credit quote are reviewed. Preserve every returned bookmaker, market, line, selection, state and timestamp. Add pagination, rate-limit handling, source-age gates and immutable source snapshots.
5. **Measure actual coverage:** compare provider Books/coverage feeds with the bookmaker directory. Store evidence-backed provider-native IDs and keep ambiguous identity matches as candidates. Report event, sport, bookmaker, market-family and selection coverage, separately for pre-match and in-play.
6. **Close priority gaps:** request written data/API access from 1xBet, PariPesa and Bet9ja (and any other strategic operator missing from both aggregators). Use direct integrations only where documentation, permission and applicable regional rights are confirmed.
7. **Treat bookmaker-hosted games separately:** standard sports-odds feeds do not establish access to Crash/Aviator, Plinko, dice or other proprietary game-round histories. Request published game rules, API/data feeds and provably-fair verification materials from the operator or game provider; do not assume an odds provider has these.
8. **Production gate:** written terms for commercial display, retention, model training, redistribution, regional use and refresh cadence; successful live tests; exact coverage report; and monitoring for stale, suspended, missing or changed markets.

## Safe status language

- `not_connected`: no authorised working connection is configured.
- `access_review`: a source or terms are being evaluated; no production permission is implied.
- `authorised`: written permission/contract or a supplier entitlement has been verified for the stated scope.
- `connected`: credentials are configured and a request can be attempted.
- `ingestion_verified`: a successful authorised live retrieval has been validated. This does not imply complete global or event coverage.

Never mark a bookmaker `connected` merely because it is listed in the directory, a website can be opened, or an undocumented endpoint responds.

## Public sources checked

- Sportradar Odds Comparison v2 API basics: https://developer.sportradar.com/odds/docs/oc-ig-api-basics
- Sportradar OC Core scope and access enablement: https://developer.sportradar.com/odds/reference/oc-core-overview
- OddsRelay Nigeria coverage: https://oddsrelay.io/coverage/nigeria
- OddsRelay API docs: https://oddsrelay.io/docs
- OddsRelay Terms of Service (effective 27 October 2026): https://oddsrelay.io/terms
- The Odds API bookmaker/region catalogue: https://the-odds-api.com/sports-odds-data/bookmaker-apis.html
- The Odds API v4 official API guide (quota-free sports catalogue, current odds, market keys and quota headers): https://the-odds-api.com/liveapi/guides/v4/
- The Odds API official usage plans and free Starter quota: https://the-odds-api.com/
- The Odds API Terms: https://the-odds-api.com/terms-and-conditions.html
- Betfair API getting started: https://support.developer.betfair.com/hc/en-us/articles/115003864651-How-do-I-get-started
- Betfair API licence types: https://support.developer.betfair.com/hc/en-us/articles/360002464152-Which-API-Licence-Do-I-Require
- Betfair API costs: https://support.developer.betfair.com/hc/en-us/articles/115003864531-Are-there-any-costs-associated-with-API-access
- Pinnacle API access: https://www.pinnacle.com/en/api

This document should be refreshed before a provider contract is accepted because coverage, availability, pricing and terms can change.
