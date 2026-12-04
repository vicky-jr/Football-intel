# Football Intel development roadmap

## Completed foundations

- [x] FastAPI application, experimental user-supplied-statistics analysis and CI.
- [x] Provider-neutral contracts, registry, bounded ingestion and partial failure reports.
- [x] SQLite scan history, event records, raw market snapshots and coverage summaries.
- [x] Historical selection price movement.
- [x] Versioned canonical market vocabulary with conservative explicit mapping.
- [x] Provider-source freshness separated from collection recency.
- [x] Persistent settlement profiles and settlement parity comparison.
- [x] Cross-provider event candidate matching with ambiguity states.
- [x] Historical result records with source provenance and correction lineage.
- [x] Decimal odds, implied probabilities, best price, overround and proportional no-vig.
- [x] Chronological model evaluation with Brier, log loss and calibration error.
- [x] Threshold alerts, persisted alert rules, event history and cooldown deduplication.
- [x] OCR-text bet-slip reconstruction and verification-required output.
- [x] Optional Tesseract/Pillow screenshot OCR endpoint with in-memory image handling.
- [x] Responsible-gambling limit checks and user-entered exposure ledger.
- [x] Proprietary-game sample analysis and seed-commitment consistency check.
- [x] Specialist evidence aggregation and confidence/abstention gate.
- [x] Observable bookmaker behaviour summaries.
- [x] Local analyst projects, evidence-linked notes and watchlists.
- [x] Python 3.11/3.12 automated test suite.
- [x] PBKDF2 password hashing, opaque revocable sessions, CSRF protection, login throttling and authentication middleware foundation.
- [x] Server-derived owner identity and account-level isolation for workspace, alert and risk-ledger routes.
- [x] Account session inventory and account-scoped revocation of other active sessions, without exposing raw session tokens.
- [x] Privacy-minimised security-event history for registration, successful/failed/rate-limited sign-ins, session creation/revocation, sign-out and CSRF failures. User access is account-scoped; retention is bounded to 180 days and raw IP addresses or authentication secrets are not stored.

## Next build priorities

### 1. Verified live data
- [x] Implement a quota-aware The Odds API v4 international adapter. It uses the free sports catalogue, preserves event/bookmaker/featured-market/outcome observations, estimates credits as requested markets × regions, requires explicit quota consent and a per-run cap, and blocks execution when the remaining-credit header is unavailable. No key or live collection is configured; Nigeria and free historical odds are not supported.
- [x] Add a read-only browser data-connections panel and local integration-status API.
  It reports only secret presence, persisted scan history and local health; it makes
  no external checks and does not infer entitlement, commercial rights or coverage.
- [x] Implement an optional OddsRelay raw-bookmaker adapter with cursor pagination,
  bookmaker-native market/selection preservation, a free account-scope check and a
  quote-first single-competition collection command. Actual raw-board calls are
  token-priced and require an explicit execution flag plus data-use confirmation.
  The adapter is not live-verified until a key, entitlement, authorised data use and
  successful feed scan are confirmed.
- [x] Research authorised global and Nigeria-specific bookmaker-feed routes and record
  access, commercial-use limits, regional coverage and integration blockers in
  [the bookmaker access plan](bookmaker-access-research.md). This research does not
  imply that any provider key, production licence or live connection has been obtained.
- Obtain and verify a Sportradar Odds Comparison key; ask Support to confirm OC Core
  trial/production entitlement, Nigeria/Africa bookmaker coverage, packages, quotas,
  pricing and storage/display rights.
- Evaluate a Nigeria-focused OddsRelay trial strictly within its evaluation terms;
  obtain an Enterprise Order before any business or end-user deployment.
- Identify direct bookmaker feeds only where authorised, prioritising 1xBet,
  PariPesa and Bet9ja gaps not covered by verified aggregators.
- Build one live provider end-to-end with exact coverage and freshness reporting.
- Preserve raw responses, provider timestamps, request IDs, pagination cursors and
  rate-limit information.

### 2. Identity and taxonomy operations
- Persist canonical provider-to-market mapping decisions with reviewer, evidence,
  version and change history.
- Build a global event-link candidate queue and human approval workflow.
- Resolve team/player aliases, competition IDs, neutral venues and event reschedules.
- Compare only fully aligned market/selection definitions and verified settlement rules.

### 3. Historical intelligence and alerts
- Collect synchronized prices, market states, event results and settlement outcomes.
- Add line movement, movement velocity, volatility and suspension/reopening analysis.
- Add scheduled alert polling and push/email delivery with retry and quiet hours.
- Build bookmaker behaviour reports with uncertainty intervals and cadence correction.

### 4. Models and AI research
- [x] Add an opt-in, provider-neutral AI Research Council API with independent reviewer roles, free-only OpenRouter routing, operator-confirmed Gemini free-tier access, optional local Ollama and manually supplied external reviews. Cloud processing requires explicit per-request consent; review packets are not persisted and model agreement is not treated as a calibrated probability.
- [x] Build the authenticated browser research console for assembling evidence packets, selecting available reviewers, pasting manual opinions, giving per-request cloud consent and comparing independent AI outputs. Local development sign-in is optional for the rest of the workspace; the AI API remains account-scoped.
- Create immutable point-in-time feature snapshots and a versioned model registry.
- Build sport/market-specific baselines and walk-forward evaluation.
- Add probability calibration, subgroup metrics, drift monitoring and independent review.
- Deploy specialist agents only when their data scope and performance are validated.
- Add evidence retrieval, source citations and numeric consistency checks to the assistant.

### 5. Bet-slip and proprietary games
- Add secure image intake and a supported OCR service.
- [x] Build read-only fixture market/selection review, explicit confirmation and atomic multi-leg resolution with latest-snapshot rechecks and verified mapping gates.
- [x] Build the first browser-based slip review workspace with text/image intake, stored fixture search, exact market/selection review, explicit per-leg confirmation and all-or-nothing multi-leg resolution. The workspace now has an account/session gate when authentication is enforced; public production deployment and full identity lifecycle remain outstanding.
- [x] Build private account-scoped submission history with automatic expiry, per-account caps, resumable draft/search/slip state, and individual or bulk deletion. Historical confirmations reset on resume; raw image bytes are never retained.
- [x] Add manual correction controls for extracted drafts and a guided form to structure unresolved lines. Corrections remain explicitly user-supplied and force a fresh fixture/market search.
- [x] Build the destination-offer review UI over the verified stored-observation endpoint; label snapshots as historical and expose per-leg blockers. Live price rechecks remain a separate authorised-feed task.
- Review and approve external-provider terms, privacy, pricing and supported-country scope before activating any third-party booking-code calls.
- Obtain a provider API key through the provider dashboard and configure it as a server-side secret; never commit it or send it in chat.
- Implement and independently test the first permitted bookmaker-specific code decoder and encoder from official format/API documentation.
- Implement authenticated API access, private handling and audit/retention controls before enabling the conversion route in any public deployment.
- Connect the first real adapters to verified canonical leg resolution, destination offer/settlement checks and authorised destination-code validation.
- Select one permitted proprietary-game pilot with published rules and versioned results.
- Add sample-size aware distribution tests and complete provably-fair verification where
  the provider publishes all required inputs and algorithms.

### 6. Product security and delivery
- [x] Add an installable Progressive Web App shell with a standalone manifest, app icon, root-scoped service worker and offline app-shell fallback. The worker caches only public static assets; account/API responses are explicitly excluded.
- Build native Android and iOS clients after the mobile web workflow and API contracts are stable; the PWA is an installable web app, not a native application.
- [x] Add an authenticated JSON account export and password-confirmed account deletion. Export includes known private account records; deletion atomically removes the user, sessions and known account-owned SQLite records while retaining shared platform data.
- Complete remaining identity lifecycle: email verification, password reset, MFA, administrator provisioning/RBAC, security-event alerting and session-management hardening.
- [x] Add a Chromium browser end-to-end test for the core text-slip → fixture/market review → full-slip confirmation → destination-offer comparison flow, using deterministic API fixtures and exercising the real served UI.
- Extend browser coverage to account lifecycle, saved-review resume, manual corrections, stale-source blocking and privacy/deletion workflows.
- Add security-event alerting and abuse detection, account recovery protections, secrets management and independent security review.
- Move production data to PostgreSQL with migrations, backups and retention.
- Add monitoring, incident response, API quotas and privacy controls.
- Build the analyst workspace UI and notification preferences.
- Validate legal, age, advertising and responsible-gambling requirements by jurisdiction.

## Release gates

- No live integration claim without a verified successful scan and data-rights review.
- No automatic event link when candidate identity is ambiguous.
- No cross-book price comparison without a canonical market and verified settlement parity.
- No source-fresh claim when provider freshness is unknown.
- No model probability without supported inputs, version, evaluation and uncertainty.
- No assistant claim without traceable source evidence.
- No claims to predict independent random outcomes.
- No guaranteed-win, guaranteed-profit or risk-free language.

- [x] Add deterministic market-batch structural quality audit for missing/duplicate provider IDs, malformed event times, invalid odds and incomplete market structures; run it automatically during ingestion and persist per-event findings/status in scan history. Raw observations remain preserved for diagnosis; reviewed/failed batches are marked unsafe in scan history. Persisted quality-pass gates protect fixture discovery, selection review, odds-history and stored destination-offer workflows. Raw snapshot and taxonomy endpoints preserve diagnostic evidence while attaching persisted quality status and explicit downstream-safety flags; inventory, capability, coverage and scan-history endpoints remain observational aggregates.


- [x] Persist immutable point-in-time feature snapshots and versioned model metadata behind an operator token.
- [x] Record forecasts and outcomes in an append-only provenance ledger; only verified, non-disputed outcomes enter evaluation.
- [x] Compare models on identical verified event/market samples using existing Brier, log-loss and calibration metrics.
- [x] Enforce persisted market-quality passes before fixture discovery, selection review, odds-history and stored destination-offer workflows.
- [x] Add account-isolated prediction ledger APIs with server-derived production ownership, per-account storage, outcome provenance and verified-only evaluation.
- [ ] Implement model training, prospective validation, calibration monitoring and carefully controlled promotion. The current recorded Poisson baseline is experimental only and does not satisfy this gate.
- [x] Complete the endpoint-wide market-snapshot consumer audit: recommendation, selection-review, movement/history and stored destination-offer paths require persisted quality passes; raw snapshot and taxonomy endpoints remain diagnostic-only and now return explicit persisted quality status and downstream-safety flags. Provider inventory, capability, coverage and scan-history routes are observational aggregates, not selection or recommendation inputs. Re-audit every new consumer before it can use stored market evidence.

- [x] Add account-isolated prediction ledger endpoints; derive production ownership from the authenticated session and prevent clients from self-verifying results.
- [x] Govern operator result adjudication with a configured source allowlist bound to exact approved HTTPS hostnames, HTTPS evidence URL and required verification note; persist the note in the append-only outcome record and integrity digest, with an additive SQLite migration.
- [x] Add an opt-in experimental Poisson baseline recorder for 1X2, total goals 2.5 and BTTS; persist model/version metadata and supplied-stat provenance, and reject forecasts made at or after event start. This baseline is not calibrated or independently validated.
- [x] Include account prediction records in export and delete the account's isolated ledger on password-confirmed deletion.
- [ ] Replace operator-manual result verification with an authorised official-results ingestion and adjudication workflow.
