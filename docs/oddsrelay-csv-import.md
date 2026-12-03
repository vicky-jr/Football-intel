# OddsRelay CSV export import

The OddsRelay dashboard CSV export can be inspected offline with
`app.providers.oddsrelay_csv.import_oddsrelay_csv`. This importer is intended
for audit, fixture-based testing and controlled historical-file ingestion. It
does not make network requests and does not replace the authenticated raw API
adapter in `app.providers.oddsrelay`.

## Supported export columns

Required columns: `last_update`, `event_id`, `sport_key`, `commence_time`,
`event`, `market`, `outcome`, `venue`, `side`, and `price`.
The `available` column is optional.

Timestamps must be ISO-8601 with an explicit timezone. Prices must be finite
decimal odds greater than 1.0. Rows are grouped by event, bookmaker venue,
market key and side. Exact duplicate observations and conflicting metadata for
the same event ID are rejected.

## Important interpretation rules

- Provider event, market and venue keys are preserved as source identifiers.
- The CSV does not contain native selection IDs in the observed export format;
  the importer leaves selection IDs null rather than fabricating them.
- An empty `available` cell means availability is unknown, not false and not
  true. The importer emits an `availability_missing` warning.
- The observed export used `h2h` for the match-result market. This mapping is
  not treated as a universal market taxonomy; market semantics require an
  explicit, reviewed mapping.
- A CSV is a point-in-time export. It cannot establish current prices or
  availability after export.
- Structural validity does not prove event identity, settlement rules, provider
  truth, complete market coverage, or commercial redistribution rights.

## Example

```python
from app.providers.oddsrelay_csv import import_oddsrelay_csv

audit = import_oddsrelay_csv("path/to/oddsrelay-export.csv")
print(audit["status"], audit["event_count"], audit["selection_count"])
```

Do not commit customer API keys or unredacted commercial feed exports to the
repository. Use synthetic fixtures for automated tests and store licensed
production data only in an access-controlled environment permitted by the
provider agreement.
