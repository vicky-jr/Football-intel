# Web and mobile product architecture

## Product delivery requirement

The product is a global multi-sport intelligence platform delivered through:
- a responsive web application usable on desktop, tablet and mobile browsers;
- dedicated Android and iOS applications;
- one shared backend and one consistent account, evidence and analysis model.

The mobile applications are first-class products, not thin links to the website. The web and mobile clients must expose the same core capabilities while adapting navigation, input, notifications and screen layouts to their environments.

## Target architecture

### Backend
Keep the existing Python/FastAPI service as the system-of-record API and intelligence backend. It owns authentication and authorisation, provider integrations, ingestion, market inventory, analysis, user workspaces, bet-slip review, alerts, audit history and persistence.

Provider credentials, bookmaker sessions, data-feed keys and privileged operations must remain server-side. A client must never call a bookmaker feed directly using a server credential.

### Web client
Build a responsive web client with Next.js and TypeScript. It should support desktop research workflows (wide market tables, comparisons, evidence panels and workspace management) and mobile-browser layouts (compact cards, search-first navigation and accessible controls).

### Native mobile clients
Build Android and iOS applications with React Native and Expo using TypeScript. Use native navigation, secure platform storage for session material, camera/photo-picker access for user-submitted slips, push notifications and platform accessibility features.

### Shared client contracts
Generate or validate TypeScript API types from the FastAPI OpenAPI schema. Keep shared domain types, API client logic, validation and non-visual business rules in reusable packages. Do not force web and native applications to share every visual component: platform-specific interaction and accessibility take priority over superficial UI reuse.

## Suggested repository evolution

Introduce a client workspace only after the API contracts and authentication boundary are stable:

- `apps/web`: Next.js responsive web application.
- `apps/mobile`: Expo React Native Android/iOS application.
- `packages/api-client`: generated, versioned API client and shared transport.
- `packages/domain`: shared TypeScript domain types and client-safe validation.
- `packages/ui`: optional cross-platform primitives only where they genuinely improve consistency.
- `app/`: existing Python backend; retain its current import structure until a deliberate migration is tested.

Adopt a workspace tool (for example pnpm workspaces) when the first client is introduced. Avoid a premature monorepo rewrite while backend ingestion and access verification are still active.

## Product experience principles

1. A user signs in once and sees the same saved workspaces, preferences, watchlists and analysis history on all devices.
2. Search and filters work across sports, competitions, events, bookmakers and the full market inventory; unsupported or unavailable markets are labelled rather than hidden.
3. Dense comparison tables are optimised for web, while mobile presents the same facts in readable cards and drill-down views.
4. Every displayed price and market status carries source and retrieval timestamps where available.
5. Bet-slip screenshots and typed selections enter a review workflow. OCR output is never treated as confirmed event/market/selection identity.
6. Push notifications are opt-in, configurable and rate-limited; quiet hours and per-alert controls are respected.
7. Accessibility, localisation, time-zone handling and low-bandwidth behaviour are designed in from the beginning.

## Delivery sequence

### Stage A — API readiness
- [x] Publish the initial versioned, secret-free `/api/v1/client/bootstrap` capability contract for web/mobile clients.
- Stabilise versioned API routes and publish the OpenAPI contract.
- Add authentication, user identity, RBAC, tenant isolation and audit events.
- Add pagination, filtering, consistent error envelopes and rate limits.
- Define client-safe response schemas that never expose provider secrets or internal-only raw payloads.

### Stage B — responsive web MVP
- Build sign-in, dashboard, sport/competition/event search and market inventory views.
- Add event detail with market/selection status, odds timestamps and evidence provenance.
- Add analysis review, saved workspaces, watchlists and alert preferences.
- Add accessible bet-slip text/image intake and correction/review screens.

### Stage C — Android and iOS MVP
- Reuse the versioned API client and domain contracts.
- Implement sign-in, dashboard, event discovery, market detail, analysis, saved items and alert preferences.
- Add camera/photo-picker intake with explicit upload consent and clear OCR limitations.
- Add push notifications only after authenticated device registration and user controls are implemented.

### Stage D — parity and release
- Add feature parity for the supported core workflows.
- Run automated API contract, unit, integration, end-to-end and device tests.
- Test low-bandwidth networks, interrupted uploads, session expiry, time zones, accessibility and supported OS versions.
- Establish privacy disclosures, data deletion/export workflows, crash monitoring and release signing.
- Publish web releases and distribute Android/iOS builds through their respective review and release processes.

## Non-goals and safeguards

- Do not build three independent backends for web, Android and iOS.
- Do not embed bookmaker credentials, feed keys or privileged service tokens in client bundles.
- Do not describe the apps as live-connected until authorised provider access and end-to-end data freshness are verified.
- Do not promise identical layouts across platforms; promise consistent data, rules and core capabilities.
- Do not begin app-store submission before authentication, privacy, security and jurisdiction-specific compliance gates are satisfied.

## Current status

This document records the approved target architecture. The repository currently contains the FastAPI backend and automated Python tests; the Next.js web client and Expo mobile applications have not yet been implemented. The first client milestone is API/authentication readiness followed by the responsive web MVP, then Android/iOS clients using the same API.
