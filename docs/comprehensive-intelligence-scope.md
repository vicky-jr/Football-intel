# Comprehensive Intelligence Scope

This document is the product-level scope baseline. It supplements the detailed
[match-context intelligence](match-context-intelligence.md),
[intelligence architecture](intelligence-architecture.md), and
[development roadmap](development-roadmap.md).

## Product principle

The intelligence engine is the product's centre. Data ingestion, infrastructure,
interfaces and integrations exist to enable evidence-led analysis. The platform is
not limited to the features already implemented: new high-value scopes should be
identified during development, assessed for feasibility and risk, and added to the
roadmap with explicit acceptance criteria.

## Match and event analysis

For every supported event, investigate the full relevant context rather than only
recent results and headline statistics. The discovery checklist includes:

- coaches, assistants, caretaker arrangements, appointments, departures, tactical
  philosophy, training changes and manager-player relationships;
- squad availability, injuries, suspensions, fitness, expected/confirmed lineups,
  roles, replacements, rotation and player workload;
- team morale and environment, reported disputes, confidence signals, contract or
  wage issues, club operations, supporter atmosphere and media pressure, while
  distinguishing evidence from speculation and private mental-state assumptions;
- tactics, formations, pressing, transitions, matchup-specific strengths, set pieces,
  player partnerships and likely in-game adjustments;
- weather forecasts and uncertainty, temperature, humidity, wind, precipitation,
  altitude, air quality where relevant, pitch dimensions, surface and condition,
  roof status and venue characteristics;
- referee and officiating appointments, historical tendencies, VAR arrangements,
  rule changes and relevant competition-specific context;
- motivation and incentives, table/qualification/relegation scenarios, tournament
  format, aggregate scores, rivalry context and rotation incentives;
- travel, time zones, rest, congestion, recovery, extra time and schedule asymmetry;
- historical performance, opponent-adjusted statistics, game-state splits and
  statistical sample reliability;
- external disruptions, security, crowd restrictions, postponements, venue changes,
  organisational changes and other newly discovered event-specific factors;
- bookmaker coverage, market definitions, odds, liquidity where known, price changes,
  suspensions and market-specific settlement conditions.

Sport-specific packs must extend the shared framework rather than reuse football
assumptions. Examples include basketball rotations and pace; tennis surface and
serve/return matchups; cricket pitch, toss and innings context; baseball pitchers,
bullpen and park factors; hockey goalies, lines and special teams.

For each factor, preserve source, publication/effective/retrieval times, confidence
or verification state, affected participants and markets, evidence conflicts,
relevance hypothesis and missingness. Research must be reconstructed as-of the
forecast timestamp. A factor is not assigned predictive weight merely because it
sounds plausible: test incremental value against a baseline using chronological,
out-of-sample evaluation.

## Multimodal intelligence

Image, screenshot, document, chart, audio and (where lawful and technically
available) video understanding are first-class analysis inputs. The system should
extract structured evidence, preserve the original meaning, flag OCR/recognition
uncertainty, compare changed images, and route extracted facts through the same
source, timestamp, validation and event/market matching controls as other evidence.
An image parse is not confirmation that the displayed information is current or
authentic.

## Multi-AI and multi-model research

The architecture should support multiple external AI providers when access, terms
and budget permit, plus open-source/local models and task-specific statistical and
machine-learning models. Agents research different questions, cite evidence,
identify missing information and challenge one another. Model/source dependence and
duplicated reporting must be measured; majority vote is not a substitute for
calibration. Provider integrations must fail transparently when unavailable and
must not imply paid services are connected when they are not.

## Bookmaker and proprietary-game algorithm research

Every included bookmaker-hosted game is a distinct research subject, with a
versioned profile for operator, game studio/provider where disclosed, game family,
jurisdiction, rules, modes, bet options, round identifiers, payout table, limits,
published RTP/house edge, settlement and source provenance.

Study every lawfully accessible aspect of the game's algorithms and mechanics:
published algorithm specifications, RNG/provably-fair design, cryptographic
commitments, seed/client-seed/nonce procedures, outcome-generation rules, probability
space, payout mathematics, theoretical RTP, house edge, volatility, distribution
tails, round independence/dependence, version changes and independent certification.
Use official documentation, authorised interfaces, reproducible tests and
statistically adequate observations. Never claim to have reverse-engineered
inaccessible proprietary source code or hidden seeds. Statistical consistency is
not proof of fairness; anomalies are not proof of manipulation; past independent
RNG outcomes do not predict the next outcome.

Each game/version requires a reproducible research plan, assumptions, sample-size
analysis, uncertainty intervals, limitations and independent review before any
conclusion is promoted.

## Continuous product improvement

During implementation, identify and assess additional opportunities such as video
computer vision, audio intelligence, spatial/sensor data, graph analytics,
simulation, causal inference, uncertainty decomposition, source reliability
learning, model drift, integrity/security monitoring, multilingual research,
personalised workspaces and proprietary model development. Add them when they
provide a defensible user benefit and can be built lawfully, safely and within the
available budget.

## Scope and release discipline

Every capability is labelled proposed, experimental, implemented, tested or
production-ready. No feature, provider, model, bookmaker, game, algorithm or
prediction is described as available until verified. Keep the zero monthly
data-provider budget unless the user explicitly approves a change. Prioritise the
intelligence engine and its research quality over infrastructure work that does
not directly unblock or protect intelligence capabilities.
