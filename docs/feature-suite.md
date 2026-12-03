# Full feature-suite status and engineering boundaries

This document maps each proposed product feature to the current implementation and the
remaining work needed before it can be considered production-ready.

## 1. Cross-book event identity

Implemented: a candidate matcher compares sport, participant names, competition and
kickoff time. It handles reversed home/away ordering, provides component scores and
separates matched, review-required, unmatched and rejected candidates.

Remaining: persistent global event IDs, candidate queues, reviewer approval, alias
management, participant IDs, neutral venues, double-headers and sport-specific matching.

## 2. Historical results and settlement rules

Implemented: a result store keeps source attribution, observed timestamps, verification
state and correction lineage. Settlement profiles are persisted with provider, sport,
canonical market, settlement policies, evidence URL and rules version.

Remaining: independently verified official result integrations, authenticated review
workflow, full settlement coverage per region and automated result reconciliation.
The public API stores submitted profiles as unverified and submitted result records as
unverified.

## 3. Odds comparison and margin removal

Implemented: decimal price validation, reciprocal implied probabilities, best quote
selection, complete-outcome overround and proportional no-vig normalisation.

Comparison is blocked when canonical market identity differs, settlement parity is not
attested, or quote freshness is stale/invalid. The complete-outcome flag must be based on
a provider inventory scan, not a guess. No-vig output is a mathematical adjustment, not a
guaranteed true probability.

Remaining: internal linking of market/selection/settlement identities from verified
provider data, quote synchronization, currency and regional rules, line comparison,
Asian line splitting and provider-specific margin methodology.

## 4. Backtesting and model evaluation

Implemented: timezone-aware chronological split, event-start leakage rejection,
multiclass Brier score, log loss, calibration bins and expected calibration error.

Remaining: historical feature snapshots, model versions, reproducible training runs,
walk-forward validation, confidence intervals, subgroup monitoring, drift detection,
market-specific benchmarks and independent holdout datasets. The existing Poisson
endpoint remains an experimental user-input baseline.

## 5. Market intelligence and alerts

Implemented: price movement trigger evaluation, provider/market-scoped persisted
alert rules, enable/disable controls, cooldown deduplication and alert history.

Remaining: scheduled evaluation, provider polling, persisted last-seen checkpoints,
notification delivery (push/email), per-user channels, quiet hours, retry/dead-letter
handling and alert performance metrics.

## 6. Screenshot and bet-slip intelligence

Implemented: optional Tesseract/Pillow screenshot OCR endpoint, input size and pixel
limits, SHA-256 image fingerprinting, in-memory image processing, OCR-token confidence,
conservative line parsing, unparsed-line preservation, combined odds calculation and
mandatory event/market verification flags.

A mode-aware intake envelope now accepts user notes and image OCR under three workflows:
`my_selections`, `ai_predictions` and `improve_selections`. It returns a submission
ID, SHA-256 source fingerprint, extracted text, parsed candidate selections and unresolved
lines. The original note is echoed in the response; image bytes are processed in memory
and are not retained. The endpoint explicitly reports downstream analysis as not run.

Remaining: semantic fixture and market recognition from arbitrary layouts, event/market
resolution, prediction and selection-review models, plus manual correction/replacement
controls and a resume-review workflow for saved submissions.
Host installation and operation of the Tesseract binary/language packs,
image quality checks, multilingual tuning, malware scanning for any future persisted
uploads, explicit consent UX, secure evidence retention, event/market resolution and
bookmaker-specific bet-slip semantics. OCR text is not semantic verification.

## Booking-code adapter governance

Implemented foundation: a bookmaker-specific decoder/encoder protocol and internal
capability registry keyed by stable operator ID. An adapter is not exposed for use unless
its format registration and integration authorisation have both been reviewed, with
HTTPS evidence, a timezone-aware review timestamp and reviewer ID. The public API is
read-only and reports registry capabilities/readiness; registration is internal.

Remaining: obtain each bookmaker's permitted format/API specification, implement and
independently test a real decoder and encoder, resolve decoded provider-native legs only
through verified canonical mappings, run destination offer and settlement checks, and
validate generated codes using an authorised bookmaker-specific workflow. The registry
is in-memory and empty by default; no bookmaker code is decoded or generated today.

## 7. Responsible-gambling and exposure management

Implemented: configurable single-stake, daily-stake, open-exposure and daily-loss limits,
self-exclusion and cooling-off blocks, plus an append-only user-entered ledger.

Remaining: account identity, user-controlled limit changes and lockouts, support links,
break reminders, account-level exposure reconciliation, time-zone-aware daily windows
and jurisdiction-specific legal review. The ledger is not connected to bookmaker APIs.

## 8. Proprietary bookmaker-game research

Implemented: game/version-scoped sample frequencies, observed return-to-player ratio,
published RTP context and SHA-256 seed-commitment consistency check. It deliberately
returns no next-round prediction.

Remaining: authorised catalogue/result ingestion, published payout/rule verification,
provider algorithm/version adapters, statistical goodness-of-fit and independence
tests, sample-size uncertainty intervals and complete provably-fair outcome validation.
A seed commitment check alone does not verify the generated outcome.

## 9. Specialist AI research team

Implemented: a specialist assessment contract that requires independent unique
specialist IDs, evidence IDs and validated findings. It can abstain or surface conflicts.

Remaining: actual sport/market specialists, independently evaluated training data,
model cards, calibrated outputs, tool permissions, prompt-injection resistance,
agent observability and disagreement adjudication. Agreement between agents is not a
calibrated win probability.

## 10. Bookmaker observable behaviour

Implemented: descriptive summaries from supplied comparable-market observation series,
including movement frequency, absolute change, suspension observations, first-observed
mover share and follow-on counts with a sample sufficiency gate.

Remaining: verified synchronized multi-provider feeds, cadence normalization,
robust missing-data treatment, segment profiles by sport/league/market and
confidence intervals. First-observed mover does not mean the bookmaker moved first.

## 11. Confidence and uncertainty

Implemented: transparent weighted evidence-readiness scoring and hard abstention
conditions for stale/unknown source freshness, unverified mapping/rules, insufficient
sample, uncalibrated models and material disagreement.

Remaining: empirically calibrate the score against real outcomes, define sport-specific
minimum samples, display uncertainty intervals and monitor subgroup failure rates.
The score is not a probability of winning.

## 12. Analyst workspace

Implemented: SQLite-backed projects, evidence-linked notes and watchlists. When
authentication is enforced, API ownership is derived from the server-side session and
foreign project access is rejected; caller-supplied owner IDs do not override the session.

Remaining: administrator roles and fine-grained permissions, audit history, export,
deletion, collaboration and a production web/mobile UI. The local SQLite MVP still needs
deployment hardening, backups, retention controls and an independent security review
before it is exposed to untrusted public traffic.

## 13. Evidence-grounded assistant

Implemented foundation: specialist assessments and workspace notes retain evidence
identifiers and can abstain where sources are insufficient.

Remaining: document/source retrieval, source freshness checks, grounded answer
generation, citation rendering, numeric verification, contradiction tracking and
continuous factuality evaluation. No conversational AI assistant has been deployed.

## 14. Private submission history

Implemented: authenticated intake stores extracted text, source fingerprints, workflow
mode and structured interpretation in a SQLite account-scoped record. History reads,
detail views, resumable review-state writes and deletion use the server-side account ID;
caller-supplied owner IDs are not accepted. Records expire after a configurable retention
period (90 days by default) and are capped per account (200 by default). Users can delete
individual records or all of their history. Review drafts, fixture search results and
selected slip legs can be restored; historical leg confirmations are reset on resume and
must be made again. Original uploaded image bytes are never accepted by the store.

Manual correction: users can edit extracted event, market, selection, odds and period
fields, or structure an unresolved line from explicit user-entered details. Editing clears
the previous candidate results so the corrected event must be searched again. The original
source submission remains unchanged; manual corrections are labelled and are not treated
as verified bookmaker data.

Remaining: correction audit/version history, retention-policy UX for administrators and
production database migration/backup controls.
The saved history is not evidence that any fixture, market, price or selection has been
verified, and does not trigger predictions or bet placement.

## Release rules

- A provider is not called integrated before a real authorised scan succeeds.
- A result is not verified solely because a client submitted it.
- Cross-book comparison requires matching event, market, selection, line, period and
  verified settlement semantics.
- Missing freshness is unknown, not fresh.
- No model output is released without supported data, evaluation and uncertainty.
- An independent RNG game is not described as predictable from previous results.
- No bet is placed and no funds are handled by these services.

## Optional third-party booking-code service

Implemented foundation: a fixed-origin HTTPS client for the Manage Bet Codes documented
`POST /v1/convert` API. It uses a server-side API key, unique idempotency key, bounded
timeouts, request/response validation and sanitised errors. It suppresses the destination
code unless the provider reports success, no partial legs, all legs converted and a
successful provider load-back. The result labels this only as third-party load-back
verification, not independent event/market/settlement verification.

The route is disabled by default and requires an internal access token plus explicit
per-request consent before transmitting the source code. The external provider's privacy
policy states it processes submitted booking codes/slips and retains conversion history
according to plan. Provider documentation states a successful target conversion costs
2 API credits. No provider key is configured and no live call has been made.

Remaining: review the provider's current terms, privacy and pricing before production use;
obtain a provider API key through its dashboard; configure secrets outside Git; test
supported bookmaker/region combinations with non-staked sample codes; and independently
compare the returned slip with destination bookmaker content. This service is not an
official API of any bookmaker and is not a substitute for native integrations.


## Selection draft interpretation and confirmation

Implemented foundation: structured notes can be parsed with the explicit grammar
`event | market | selection | decimal odds [| period]`. Each row remains unconfirmed;
ordinary prose or legacy selection/odds lines are preserved as unresolved rather than
interpreted as fixture or market facts. Users must confirm the event, market and pick.

A separate resolver requires explicit `user_confirmed=true` and provider-native event,
market and selection IDs. It uses only the persistent registry's verified mappings and
returns consolidated canonical legs only when every row resolves. Partial slips do not
produce a consolidated canonical slip. These canonical legs can then be passed to the
existing stored destination-offer workflow.

Remaining: interactive correction UI, fixture search and disambiguation against current
provider inventory, direct linking of OCR rows to user-confirmed candidates, richer
sport-specific market parsers and a combined user-facing slip review experience. This
is not visual AI fixture recognition or an AI prediction service.


## Stored fixture discovery

Implemented foundation: a fixture search service queries provider events with persisted
market snapshots, extracts participants from provider-native fields where available,
ranks candidate fixtures using team names and optional competition/kickoff context, and
returns source IDs plus the latest stored market, selection and odds evidence. Snapshot
age is reported as fresh, stale or unknown. Even strong matches are labelled
`requires_user_confirmation`; no canonical event link is created automatically.

Remaining: broaden supported provider-specific participant layouts, connect an interactive
correction UI to current global fixture inventory, add event reschedule/neutral venue and
multi-leg ambiguity workflows, and refresh quotes before any final bookmaker slip review.
Search results cover only fixtures present in local persisted provider snapshots.

## 15. Provider market-batch data quality

Implemented foundation: a deterministic structural audit checks event identity and
sport fields, timezone-aware start times, market and selection structure, duplicate
provider-native IDs, and finite decimal prices. It runs both through
`POST /api/v1/data-quality/market-batch` and automatically on each provider event-market
batch during ingestion. Findings, per-event pass/review/fail status and counts are
included in persisted scan history. Raw observations are retained for diagnosis even
when a batch requires review; a warning or error marks the scan partial and records the
batch as unsafe. Enforcing that status at every downstream read/decision endpoint remains
follow-up work.

The audit is deliberately limited: it cannot prove that a provider is truthful, that
an event or participant is correctly identified, that market settlement semantics are
correct, or that a bookmaker's full market inventory was returned. Those remain separate
verification gates. A passing structural audit is not a prediction or a confidence score.


## Model registry and prediction evidence

- Versioned model metadata and immutable point-in-time feature snapshots are persisted in SQLite.
- Registry endpoints require `FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN`; missing configuration returns a fail-closed response.
- The append-only prediction ledger records probability distributions, model versions, timestamps, feature snapshot references and source provenance. Outcome history is append-only, supports corrections, and exposes only verified, non-disputed outcomes to evaluation.
- Paired comparison evaluates models on identical verified event/start/market/selection observations. Lower Brier, log-loss and calibration error are descriptive indicators, not proof of future performance.
- The ledger service is not exposed through public API routes pending tenant/account ownership isolation.

## Persisted market-quality enforcement

Fixture discovery, selection preview/confirmation, odds-movement history and stored destination-offer construction require a matching per-event structural quality pass from the originating scan. Missing or non-pass audits fail closed. This gate does not prove provider authenticity, settlement equivalence or complete market coverage.


## Account-scoped prediction ledger API

Prediction ledgers are stored in separate SQLite files keyed by a one-way digest of the authenticated account ID. In production, the session identity overrides any caller-supplied owner ID. Forecasts, outcome history, list queries and retrievals are isolated per account. User-submitted outcomes are always stored as unverified, even if the request attempts to set `verified=true`. Only the operator-token-protected verified-outcome route can append a verified result. Model comparison of caller-supplied forecast batches is also operator-token protected. Account export includes the owner's ledger; password-confirmed account deletion removes the corresponding ledger file and SQLite sidecars.
