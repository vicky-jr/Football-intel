# Bookmaker market observation coverage

The authenticated API endpoint `GET /api/v1/coverage/bookmakers` summarizes
bookmaker/sport/competition/market observations from persisted provider market
snapshots.

Each row is grouped by provider, source bookmaker ID, sport, competition,
source market ID, period and line. It reports observed event counts,
observation counts, selection observations and the latest capture time.

## Evidence semantics

- A row means the bookmaker/market was present in at least one stored snapshot.
- A missing row does **not** prove that the bookmaker is unsupported, the market
  is unavailable, or the bookmaker does not offer that sport.
- Coverage is limited to the provider key, region, product, scan dates,
  competitions and events actually collected.
- This report is not a live availability check. Use a fresh, authorised scan
  and event-level bookmaker market response to verify current prices.
- It does not establish commercial display, retention, training or redistribution
  rights.

The report intentionally does not infer missing bookmaker coverage from the
provider's regional directory. In particular, SportyBet and Bet9ja should only
be described as observed for the scope actually present in stored snapshots.
