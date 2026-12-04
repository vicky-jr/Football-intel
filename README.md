# Football Intel

Football Intel is an experimental, bookmaker-agnostic, multi-sport market-analysis and
sports-intelligence platform. It is being developed as a research product, not as a
guaranteed-betting or automated wagering service.

## Product mission

The platform aims to study real sports markets and bookmaker-hosted proprietary games
(virtual sports, crash games, wheels, dice and other formats) using authorised data,
published rules and reproducible analysis. It preserves original source observations,
builds a common market vocabulary, evaluates models chronologically and reports
uncertainty rather than manufacturing confidence.

The system does not claim access to bookmakers' private source code, trading models or
random-number generators. Historical independent random outcomes are not a reliable way
to predict the next independent outcome.

## Current capability foundations

- **Installable mobile web app:** the browser workspace has a standalone PWA manifest, app icon and root-scoped service worker. Offline caching is limited to the public app shell; private account/API responses are never cached. Native Android and iOS clients remain future work.

- **Provider-neutral ingestion:** provider registry, bounded async discovery, partial
  failure/coverage-warning reporting and timestamped SQLite market snapshots.
- **Sportradar Prematch adapter:** documented v2 Books, Sports, Competition, Schedule
  and Event Markets feed integration, pagination metadata, access-tier detection,
  bookmaker-specific market snapshots and a mock end-to-end test. The connector is
  implemented but no live API key or authorised live scan has yet been verified.
- **OddsRelay raw bookmaker adapter:** optional region-scoped discovery and raw-board
  ingestion, cursor pagination, per-bookmaker/per-market/per-selection preservation,
  server-header authentication, free access-scope checks and quote-first single-
  competition collection. Raw odds calls consume provider tokens and are never made
  during app startup. No API key, live collection or business-use licence is yet
  configured or verified; trial access must remain within the supplier's terms.
- **The Odds API v4 adapter:** optional global/international current-odds source
  using a quota-free sports catalogue and explicit featured-market scans. Bookmaker
  IDs are learned from event-level odds responses; current regional and market scope
  is retained in each source snapshot. The public free Starter plan lists 500 credits
  per month; each odds query is budgeted at markets × regions, and collection requires
  an explicit CLI confirmation and a per-run credit ceiling. Nigeria is not a listed
  region; historical odds are paid-only. No API key or live collection is configured.
- **Market identity:** versioned canonical definitions and explicit provider mappings.
  Unknown markets remain unclassified; there are no production bookmaker mappings loaded.
- **Settlement rules:** persistent, versioned rule profiles and semantic comparison.
  Profiles submitted through the API are stored as unverified; official evidence review
  is required before they can support comparisons.
- **Cross-provider events:** candidate matching uses sport, participants, competition
  and kickoff time. Ambiguous matches require review; global event linking is not yet a
  durable approved workflow.
- **Odds research:** decimal odds, reciprocal implied probabilities, best available
  quoted price and proportional no-vig normalisation. Overround is shown only when a
  complete mutually exclusive outcome set is attested.
- **Historical evidence:** event results retain source name, URL, timestamp, verification
  status and correction lineage. User-submitted API results are not marked verified.
- **Market movement and alerts:** historical selection prices, threshold alert rules,
  cooldown deduplication and stored alert events. Push/email/mobile notification delivery
  is not implemented yet.
- **Model evaluation:** chronological leakage checks, multiclass Brier score, log loss
  and expected calibration error. No production-trained or calibrated model is claimed.
- **Bookmaker behaviour:** descriptive summaries of observed price changes, suspensions,
  first-observed mover share and follow-on behaviour, with sample-size gates.
- **Bet-slip intelligence:** includes an optional Tesseract/Pillow screenshot OCR endpoint and
  a text parser that preserves unparsed lines. It requires the Tesseract system executable;
  images are processed in memory and not retained by the endpoint.
- **User-directed bet-slip intake:** mode-aware text and image submission endpoints support
  `my_selections`, `ai_predictions` and `improve_selections`. They return a source
  fingerprint, extracted text, parsed candidate lines and unresolved content. The image
  endpoint currently performs OCR only; it does not visually identify fixtures or make
  predictions. Authenticated submissions are stored in private account-scoped history
  with automatic expiry, per-account caps, individual/bulk deletion and resumable review
  progress. Users can correct extracted event, market, selection and odds fields or
  structure an unresolved line manually. Corrected drafts must be searched again against
  stored fixture evidence. Resume restores drafts, fixture candidates and selected legs,
  but clears historical confirmations so every leg must be confirmed again. Original
  image bytes are never saved.
- **Stored fixture discovery:** searches provider events with locally persisted market
  snapshots, ranks team/fixture candidates using participant, competition and optional
  kickoff similarity, and returns source IDs, available market/selection IDs, odds evidence
  and snapshot freshness. Every candidate requires user confirmation; the search is not a
  global live fixture catalogue and never invents missing events.
- **Fixture selection review:** a read-only endpoint accepts exact provider event, market, selection and (when needed) bookmaker IDs, reloads the newest stored snapshot, checks quote age, timestamp validity, market state and odds shape, and returns an explicit review preview. A separate confirmation endpoint requires the exact bookmaker ID, a fresh selectable snapshot and explicit user confirmation before attempting verified event/market/selection mapping. A 30-second clock-skew tolerance avoids rejecting captures recorded just ahead of the API host clock. Neither endpoint generates bookmaker codes or places bets.
- **Selection-draft review:** a strict pipe-delimited note parser turns explicit
  `event | market | selection | odds [| period]` rows into unconfirmed drafts. Free-form
  lines are retained as unresolved rather than guessed. A separate all-or-nothing endpoint
  resolves provider-native IDs only after explicit user confirmation and verified event,
  market and selection mappings. It returns canonical legs for the existing stored
  destination-offer check; no booking code is generated at this stage.
- **Booking-code conversion orchestrator:** an end-to-end workflow now sequences the
  registered source decoder, verified native-to-canonical leg resolver, stored destination
  offers/settlement checks and destination encoder. It refuses partial slips. Any produced
  code is labelled pending bookmaker-side validation. The workflow is blocked by default
  because no real adapters are registered.
- **Booking-code adapter governance:** a bookmaker-specific decoder/encoder protocol and
  verification-gated capability registry are defined. The registry starts empty and
  requires reviewed format evidence plus confirmed authorisation before exposing any
  decode/encode capability. No generic decoder or real bookmaker adapter is registered.
- **Optional external code-conversion provider:** an HTTP client for the documented
  Manage Bet Codes `POST /v1/convert` API is implemented with TLS, API-key header,
  idempotency keys, strict full-slip/load-back verification, response sanitisation and
  no local source-code persistence. It is disabled by default, requires an internal access
  token and explicit per-request consent, and can incur 2 provider API credits per
  successful target. It is a third-party service, not an official bookmaker API.
- **Cross-bookmaker bet-slip portability foundation:** canonical legs can be checked against
  destination offers using exact event, market, selection, period and line identity, plus
  event verification, market mapping, settlement comparability, market-open and freshness
  gates. A stored-observation workflow now discovers destination offers from persisted
  snapshots only when bookmaker source links and event, market and selection mappings are
  verified, and when both bookmakers have a unique verified comparable settlement profile.
  Historical snapshots are freshness-gated and retain source evidence. The workflow returns
  a portability plan only; bookmaker-specific booking-code decoding/encoding and live
  destination validation are not implemented yet.
- **Portability identity catalogue:** persistent provider-scoped event, market and
  selection mappings begin as candidates and require a reviewer, timestamp and HTTPS
  evidence to become verified. Their review history is append-only. Mapping writes remain
  internal until authenticated administration and permissions are available.
- **Responsible-gambling controls:** configured single-stake, daily-stake, exposure,
  daily-loss, self-exclusion and cooling-off checks, plus a user-entered risk ledger.
  The ledger is not connected to bookmaker accounts.
- **Proprietary-game laboratory:** sample outcome frequencies, observed payout/stake
  ratios, published RTP context and a SHA-256 seed-commitment consistency check.
  Full game-outcome verification requires each game's published algorithm and inputs.
- **Specialist research interface:** evidence-gated specialist assessments, conflict
  reporting and abstention. Actual specialist AI models/agents have not been deployed.
- **Confidence and analyst workspace:** transparent evidence-readiness scoring, local
  projects, evidence-linked notes and watchlists. Authenticated workspace, alert and
  risk-ledger requests use server-derived account ownership when authentication is enforced;
  production roles, audit, lifecycle controls and operational hardening remain outstanding.

See [the complete capability notes](docs/feature-suite.md), [bookmaker access research and integration plan](docs/bookmaker-access-research.md), [market taxonomy](docs/market-taxonomy.md),
[settlement rules](docs/settlement-rules.md), [data quality](docs/data-quality.md) and
[the development roadmap](docs/development-roadmap.md).

## Account security foundation

The API now includes a local account and session foundation. Passwords are stored as salted PBKDF2-HMAC-SHA256 hashes (600,000 iterations by default); raw passwords and session tokens are not stored. Sessions use opaque random cookies whose hashes are persisted, expire after 12 hours, and can be revoked. The session cookie is HttpOnly and SameSite=Strict; a separate CSRF cookie is bound to the server-side session and checked against the request header for state-changing API calls when authentication is enforced. Login attempts and registration attempts are rate-limited using hashed identifiers. Authenticated workspace, alert and risk-ledger operations use the server-side account ID rather than trusting client-supplied owner IDs.

To enforce authentication, set `FOOTBALL_INTEL_ENV=production` or `FOOTBALL_INTEL_REQUIRE_AUTH=true`. Production mode requires authentication by default and enables Secure cookies by default; serve it only over HTTPS. Registration is disabled by default in production. Provision initial or invited accounts on the server with `python scripts/create_user.py`; the utility prompts for the password without exposing it in process arguments. Public self-registration can be enabled with `FOOTBALL_INTEL_REGISTRATION_ENABLED=true` only where suitable account-verification and abuse controls exist. Local development defaults to authentication not being required so the API can be explored without a login.

The account workspace includes active-session management and a recent security-activity view. Signed-in users can review session creation/expiry times, revoke other active sessions, and inspect account-scoped registration, sign-in, session and CSRF events. Security history is retained for up to 180 days; anonymous failed sign-ins cannot be attributed to an account. Audit records do not store raw IP addresses, email addresses, passwords, session tokens or CSRF tokens.

Signed-in users can download a JSON account export containing unexpired bet-slip submissions and review state, analyst projects/notes/watchlists, user-entered risk-ledger records, alert rules/events and retained security events. The export omits passwords, password hashes, session/CSRF tokens and API keys. Original image bytes and AI research packets/results are not stored by those services; shared provider observations and global bookmaker/reference data are not private account data and are not included.

Account deletion requires a valid session, re-entering the current password and typing `DELETE MY ACCOUNT`. In one SQLite transaction it removes the user and currently implemented private account-owned records from submission history, analyst projects and their notes/watchlists, alert rules/events, the user-entered risk ledger, sessions and security-event history. Shared platform data is retained. The endpoint is intentionally high-friction and the deletion cannot be undone.

This remains an identity foundation, not a complete identity platform or a public-production security certification. Email verification, password recovery, MFA, administrator provisioning/roles, security-event alerting and a formal security review are still required before an internet-facing multi-user launch. When authentication is not required in local development, legacy owner-id parameters remain available for development compatibility; they are overridden by the authenticated account whenever a valid session is present.

Auth endpoints: `/api/v1/auth/config`, `/api/v1/auth/register`, `/api/v1/auth/login`, `/api/v1/auth/me`, `/api/v1/auth/sessions`, `/api/v1/auth/security-events`, `/api/v1/auth/data-export`, `DELETE /api/v1/auth/account` and `/api/v1/auth/logout`.


## Free-tier AI Research Council (preview)

Football Intel now exposes an opt-in, account-scoped multi-model review API. It is designed to use no-paid-API routes where available; it does not imply that every commercial AI offers a free developer API.

Supported routes:

- **Ollama (local):** install Ollama on the same machine that runs the Football Intel server, download a model such as `qwen3:4b`, and set `FOOTBALL_INTEL_OLLAMA_ENABLED=true`. Set `FOOTBALL_INTEL_OLLAMA_MODEL` or `FOOTBALL_INTEL_OLLAMA_BASE_URL` to change the defaults. Local inference uses your machine's CPU/RAM/GPU and has no per-request provider API fee.
- **OpenRouter free models:** set `OPENROUTER_API_KEY`. The default model is `openrouter/free`; alternatively configure a model ID ending in `:free`. Any other model ID is blocked by the adapter. There is no paid-model fallback. Free-model quotas are controlled by OpenRouter and can change.
- **Google Gemini:** set `FOOTBALL_INTEL_GEMINI_API_KEY`, `FOOTBALL_INTEL_GEMINI_MODEL` to a model currently eligible for your project's free tier, and `FOOTBALL_INTEL_GEMINI_FREE_TIER_CONFIRMED=true` only after checking eligibility and billing configuration. Prefer a dedicated project without billing attached. Google states that free-tier content may be used to improve its products, so do not send sensitive personal or account data.
- **Claude, Grok, Mistral and Perplexity:** use their free consumer websites where available, then add the resulting independent opinions to `manual_reviews`. This avoids pretending their web subscriptions are free API access. Provider websites, APIs, quotas and terms can change.

Provider secrets are server environment variables only; never put keys in source control, browser JavaScript, a request body or a chat message. The API-key values are never returned by the provider-status endpoint.

Authenticated endpoints:

- `GET /api/v1/ai-research/providers` — reports configured/available routes without exposing secrets.
- `POST /api/v1/ai-research/reviews` — runs selected independent reviews over a bounded evidence packet and may include manually pasted opinions.

Example request:

```json
{
  "task": "event_analysis",
  "question": "Audit these event and market observations. Identify missing evidence and alternative scenarios.",
  "evidence": [
    {"id": "E1", "label": "Stored fixture observation", "content": "Paste the verified observation here."},
    {"id": "E2", "label": "Market observation", "content": "Paste the exact bookmaker market and timestamp here."}
  ],
  "providers": ["ollama", "openrouter", "gemini"],
  "allow_external_processing": false,
  "manual_reviews": [
    {"reviewer": "Claude (manual)", "response": "Paste the independent review here."}
  ]
}
```

Cloud providers are not sent the packet unless `allow_external_processing` is explicitly `true`. Local Ollama may run without cloud consent when enabled and selected. Requests and returned reviews are not persisted by this API. The system gives reviewers different roles (evidence reviewer, challenger, quantitative/settlement auditor), but does not average their opinions or treat model agreement as a true probability or a betting recommendation. Deterministic evidence, market settlement rules and prospective model backtests remain authoritative.

The browser workspace includes an authenticated **AI Research Council** panel. It shows configured reviewer routes, lets an analyst prepare a bounded evidence packet, select ready local/cloud reviewers, paste manual reviews from free consumer sites, and compare each review independently. External/cloud evidence processing requires an explicit per-request consent checkbox. The panel displays abstentions, evidence IDs, concerns, missing information, calculation checks, probability-claim caveats and skipped-provider reasons. Review packets and results are not saved by this API. A local development account can be used for the AI research panel without forcing sign-in for the rest of the local workspace; production continues to require authenticated sessions.

No provider is connected automatically until the server operator configures it. The panel does not generate betting picks, average model opinions into probabilities, or establish that a model has a predictive edge.

## Browser workspace

Start the API locally, then open `http://localhost:8000/app` for the initial bet-slip review workspace. It supports written notes and PNG/JPEG/WebP OCR intake, fixture candidate search against locally stored snapshots, exact bookmaker-market-selection review, individual confirmation and all-or-nothing multi-leg mapping resolution. A fully resolved canonical slip can then be checked against stored destination-bookmaker observations through verified bookmaker links, canonical mappings and comparable settlement profiles. The workspace labels those prices as historical observations, displays per-leg mapping blockers and never generates booking codes or places bets. AI prediction and AI-assisted selection improvement are shown as not yet available until validated models and their evidence pipelines are implemented. The current workspace is an engineering MVP. Production authentication is available through the account/session foundation, but email verification, password recovery, MFA, deployment hardening and a formal security review are still outstanding.

## Accounts and deployment

See [the account, credentials and owner-action checklist](docs/accounts-and-owner-actions.md) for the exact provider accounts, secret names, hosting requirements and steps that require the owner. See [deployment operations](docs/deployment.md) for the Docker setup and production security requirements.

## Running locally

Python 3.11 or 3.12 is exercised in CI.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open `/app` for the browser workspace and `/docs` for the interactive API reference. Authenticated submissions retain extracted text and structured review state for 90 days by default (maximum 200 per account); configure `FOOTBALL_INTEL_SUBMISSION_RETENTION_DAYS` and `FOOTBALL_INTEL_SUBMISSION_MAX_PER_ACCOUNT` to change these defaults. Users can delete one or all saved submissions. Original uploaded image bytes are never stored. Screenshot OCR uses Pillow and pytesseract,
  and also requires the Tesseract executable and suitable language data to be installed on the host.
  The default SQLite database is
`data/football_intel.sqlite3`. Set `FOOTBALL_INTEL_DB_PATH` to choose another path.
The `data/` directory and SQLite database files are excluded from Git.

## Development and browser end-to-end tests

Install the development dependencies and the Chromium browser before running the suite:

```bash
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
python -m pytest -q
```

The browser end-to-end suite starts an isolated local FastAPI process and exercises the
real browser workspace in Chromium. Bookmaker and provider API responses are deterministic
test fixtures; passing these tests verifies the user workflow and API contract handling,
not live bookmaker access or live offer availability. CI installs Chromium and runs the
suite on Python 3.11 and 3.12.

## Verify Sportradar account access from GitHub

1. Obtain an Odds Comparison API key directly from Sportradar.
2. In GitHub, open **Settings → Secrets and variables → Actions**.
3. Create a repository secret named `SPORTRADAR_ODDS_API_KEY` and paste the key there—not into a source file, issue, commit or ChatGPT message.
4. Open the **Actions** tab, select **Check Sportradar account access**, choose the provisioned access level, and run the workflow.
5. Inspect the run summary for authentication status, `X-Origin-Id` access tier and visible catalogue counts.

The check makes only Books and Sports discovery requests. It does not collect event odds or
print detailed bookmaker catalogues. OC Core access is enabled by Sportradar Support and
must not be assumed from the presence of an API key.

## First authorised Sportradar scan

The Prematch adapter follows the documented Odds Comparison v2 feeds. It runs only when
a server-side API key is configured. Credentials are never stored in Git. The access-check
workflow above is the recommended first validation before running a scoped collection.

```bash
export SPORTRADAR_ODDS_API_KEY="your-server-side-key"
export SPORTRADAR_ACCESS_LEVEL="trial"
python scripts/collect_sportradar_prematch.py 2026-11-28 --sport-id "sr:sport:1" --competition-id "sr:competition:17"
```

Use `production` only when the account is provisioned for production. The scan reports
the `X-Origin-Id` access tier and bookmaker count returned by that key. An `oc_us`
response is not global-core access; OC Core must be enabled by Sportradar Support.
The script stores raw Books/Sports/Competition discovery inventory, event records and
bookmaker-specific market snapshots in local SQLite. The sport and competition filters
are optional; use IDs returned by the discovery feed rather than guessing them.

## The Odds API v4 — international free-tier route

This is a supplementary current-odds source, not a Nigeria feed. The API's sports
catalogue is quota-free. The free Starter plan currently advertises 500 credits/month;
a current odds request is budgeted at one credit per requested market per bookmaker
region. Football Intel defaults to one region (`eu`) and one featured market (`h2h`),
so an explicit single-sport collection is estimated at one credit. More regions or
markets increase that estimate. Historical odds are not included in the free plan.

Configure the server-side key (never commit it, put it in browser code or send it in
chat), then inspect the free catalogue and quota headers:

```bash
export THE_ODDS_API_KEY="your-server-side-key"
python scripts/check_the_odds_api_access.py
```

The check calls only the free sports catalogue. To inspect a collection estimate
without requesting odds:

```bash
python scripts/collect_the_odds_api.py --sport-key soccer_epl --regions eu --markets h2h
```

That command is a free catalogue lookup and prints a one-request estimate. Actual
current odds collection requires both explicit flags and a hard credit ceiling:

```bash
python scripts/collect_the_odds_api.py \
  --sport-key soccer_epl \
  --regions eu \
  --markets h2h \
  --max-estimated-credits 1 \
  --execute-odds-scan \
  --confirm-quota-use
```

Only use sport keys returned by the free catalogue. The collector refuses past dates,
unknown remaining quota, estimates over the specified cap and execution without the
confirmation flag. It makes one sport/date/region/featured-market request and does not
poll automatically. Bookmaker identities are recorded only when actually observed in
returned odds. Nigeria is not a supported region in the current public region list;
an EU 1xBet observation does not prove Nigerian 1xBet access. The bulk endpoint fetches
only selected featured markets and is not a complete inventory of all bookmaker
specials, alternate lines, periods or player props.

## API groups

- `/api/v1/coverage`, `/api/v1/scans`: ingestion coverage and scan history.
- `/api/v1/capabilities`, `/api/v1/providers/{provider_id}/capabilities`: observed source capability and scope reports.
- `/api/v1/providers/health`, `/api/v1/providers/{provider_id}/health`: recorded provider scan health, staleness, duration and recurring failure stages. These are local scan metrics, not independent uptime probes.
- `/api/v1/discovery/inventory`: raw Books, Sports and Competition discovery catalogue.
- `/api/v1/integrations/sportradar/status`: local credential configuration status (no provider call).
- `/api/v1/integrations/status`: read-only provider key-presence and persisted scan status; makes no external calls and never returns secrets.
- `/api/v1/taxonomy/definitions`: canonical market definitions.
- `/api/v1/settlement-rules`: settlement profiles.
- `/api/v1/events/match`: candidate cross-provider event matching.
- `/api/v1/odds/compare`: comparable quote calculations.
- `/api/v1/models/backtest`: chronological forecast evaluation.
- `/api/v1/alerts`: persistent price alert rules, cooldown evaluation, enable/disable and alert history.
- `/api/v1/bet-slips/ocr`, `/api/v1/bet-slips/reconstruct`: screenshot OCR and supplied-text reconstruction.
- `/api/v1/bet-slips/submissions/selection-drafts`: parse explicit `event | market | selection | odds [| period]` rows into reviewable drafts; ambiguous lines are retained for correction.
- `/api/v1/auth/*`: account configuration, registration, login, current-session introspection and logout; enforce production authentication with `FOOTBALL_INTEL_ENV=production`.
- `/api/v1/bet-slips/fixtures/search`: search stored provider fixture/market evidence and rank candidates; all candidates require explicit user confirmation.
- `/api/v1/bet-slips/fixtures/review-selection`: re-read the latest stored snapshot for one exact provider-native market/selection/bookmaker identity and return a freshness/status-gated preview.
- `/api/v1/bet-slips/fixtures/confirm-selection`: recheck the latest snapshot and require explicit confirmation plus verified native identity mappings before returning one canonical leg.
- `/api/v1/bet-slips/fixtures/confirm-selections`: recheck every leg in a multi-selection slip and return canonical legs only when every review, confirmation and mapping succeeds.
- `/api/v1/bet-slips/selections/resolve-confirmed`: resolve user-confirmed provider event/market/selection IDs only through verified mappings; canonical legs are returned only when every selection resolves.
- `/api/v1/bet-slips/submissions/text`, `/api/v1/bet-slips/submissions/image`: mode-aware intake using `my_selections`, `ai_predictions` or `improve_selections`; image intake currently provides OCR and a source fingerprint only.
- `/api/v1/bet-slips/booking-code-adapters`, `/api/v1/bet-slips/booking-code-adapters/conversion-readiness`: reviewed adapter capabilities and decoder/encoder readiness; no real adapters are registered yet.
- `/api/v1/bet-slips/convert-booking-code`: experimental end-to-end native conversion orchestrator; disabled by default and blocked until source and destination adapters are registered.
- `/api/v1/bet-slips/convert-via-third-party`: optional Manage Bet Codes conversion route, disabled by default; requires `FOOTBALL_INTEL_ENABLE_MANAGE_BET_CODES=true`, `FOOTBALL_INTEL_MANAGE_BET_CODES_ACCESS_TOKEN`, `MANAGE_BET_CODES_API_KEY`, and per-request `allow_third_party_processing=true` consent.
- `/api/v1/bet-slips/portability-check`: canonical cross-bookmaker leg mapping against explicitly supplied offers.
- `/api/v1/bet-slips/portability-check-stored`: destination discovery from stored observations, using verified bookmaker source links, verified event/market/selection mappings and uniquely matched verified settlement profiles. Prices are historical snapshots, not guaranteed live quotes.
- `/api/v1/bet-slips/mappings`, `/api/v1/bet-slips/mappings/summary`: reviewed canonical event, market and selection identity mappings used as prerequisites for safe portability.
- `/api/v1/bet-slips/resolve-native-leg`: translate provider-native IDs into a canonical leg only when all event, market and selection mappings are verified.
- `/api/v1/risk`: configured risk checks and user-entered records.
- `/api/v1/games`: proprietary-game descriptive research.
- `/api/v1/bookmakers/behaviour`: observable behaviour summaries.
- `/api/v1/intelligence`: specialist aggregation and evidence confidence.
- `/api/v1/results`: historical result records.
- `/api/v1/workspaces`: local analyst projects, notes and watchlists.

## Important production limitations

No bookmaker feed or live result provider is currently verified. The Sportradar Prematch adapter, OddsRelay Nigeria raw-odds adapter and The Odds API v4 international adapter have been implemented and tested using mocked API
responses, but none has completed a live authenticated scan. Account entitlements,
regional bookmaker coverage, terms, storage rights and redistribution rights must be
confirmed before any is described as a live integrated source. The browser Data
connections panel reports only server-side key presence and local scan history; it
does not perform provider probes. The Odds API v4 adapter covers only selected
featured markets/regions per request (not every bookmaker market) and the free plan
does not provide historical odds. Nigeria is not among its listed regions. The current
Sportradar adapter handles competition-based and stage-based pre-match schedules.
Live Odds, player-props and futures packages are not yet implemented.

The API is an engineering MVP and is not production-secure for public multi-user use.
Before deployment it needs authentication, role-based access control, tenant isolation,
secret management, rate limiting, audit trails, privacy/retention controls, backups,
monitoring and security review. Analyst workspace and user-entered risk records are
currently local storage foundations, not secure account services.

Native booking-code conversion is disabled unless explicitly enabled with `FOOTBALL_INTEL_ENABLE_BOOKING_CODE_CONVERSION=true`. Third-party conversion requires its separate enablement flag, internal access token, server-side API key and explicit per-request processing consent. These experimental endpoints must only be enabled behind authenticated and authorised access controls, rate limits and privacy protections.

Push notifications, deployed specialist AI models,
an immutable model registry, walk-forward training pipelines, live provider verification and production settlement verification remain future integration work. API request
flags and user-provided material are not themselves proof that a source or rule is true.

No guaranteed-win, guaranteed-profit, risk-free or next-RNG-outcome claims are made.


## Global bookmaker directory

The API exposes `GET /api/v1/bookmakers` as a seed directory of operators being
tracked for discovery. Directory presence is **not** proof of an integration, data
licence, geographic availability or live market coverage. Each entry reports its
current integration state separately. The directory is designed to expand as new
operators and authorised data sources are researched.


The bookmaker directory is persisted in the configured SQLite database and exposes
search, region filters and verification summaries. Trusted internal mutations now
write append-only, hash-chained audit events for operator and source-identity review
decisions; public write and audit-read routes remain disabled until authentication
and role-based access control exist. See [the persistent directory design](docs/global-bookmaker-directory.md).

The browser workspace now includes a read-only **Data connections** panel. It shows
server-side secret presence (never secret values), locally persisted scan summaries,
provider health records and the global bookmaker candidate directory. Its status
endpoint makes no external provider calls. A configured key is not treated as proof
of entitlement or commercial data rights, and directory presence is not live access.

- **Market data quality audit:** deterministic checks run on provider market batches
  during ingestion and through a review endpoint. Severity-coded findings and
  per-event statuses are persisted in scan history. Raw observations are retained even
  when a batch needs review; downstream enforcement of the audit status is still being
  implemented. Passing the structural audit does not prove source
  authenticity, settlement correctness or complete bookmaker market coverage.


### Model governance and evaluation foundations

The model registry records versioned model metadata and immutable point-in-time feature snapshots. Registry endpoints require the operator secret `FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN` via `X-Model-Registry-Token`; they fail closed when it is not configured. These are governance foundations, not model training or production inference.

The prediction ledger stores append-only forecast and outcome records with temporal-leakage checks, provenance and verified-only evaluation views. It is deliberately not exposed as a public multi-user API until tenant ownership and isolation are designed.

Paired model comparison uses only verified outcomes and exact event/start/market/selection intersections. It reports descriptive Brier, log-loss and calibration deltas; it does not claim statistical significance or automatically promote models.


- **Account-scoped prediction ledger:** each authenticated account has an isolated append-only forecast/outcome ledger. User-submitted outcomes remain unverified; only an operator-token-protected workflow can record a verified result. Verified adjudications require an allowlisted source, HTTPS evidence URL and verification note; the note is persisted in the append-only record and included in its integrity digest. Existing SQLite ledgers are migrated on open. Account export includes ledger records and password-confirmed deletion removes the account's ledger file.
- `POST /api/v1/models/predictions`, `GET /api/v1/models/predictions`, `GET /api/v1/models/predictions/{forecast_id}` — account-scoped forecast creation and retrieval.
- `POST /api/v1/models/predictions/{forecast_id}/outcomes` — append a user-submitted, unverified outcome.
- `POST /api/v1/models/predictions/{forecast_id}/verified-outcomes` — operator-token-protected append of a manually verified outcome. Configure `FOOTBALL_INTEL_VERIFIED_RESULT_SOURCES` as a comma-separated allowlist and `FOOTBALL_INTEL_VERIFIED_RESULT_SOURCE_HOSTS` as a JSON object mapping each exact source name to its approved hostname list; each request must include an HTTPS `source_url` whose hostname exactly matches that source mapping and a `verification_note` of at least 20 characters. The verification note is retained with the immutable outcome evidence. This is a manual adjudication control, not an automated official-results feed.
- `GET /api/v1/models/predictions/evaluable` — only verified, non-disputed outcomes are returned for evaluation.
