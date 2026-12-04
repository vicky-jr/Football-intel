# Authentication and tenant-isolation implementation plan

## Security objective

The API is currently an engineering/research MVP. Several endpoints accept caller-supplied owner identifiers, and the service does not yet establish a verified user identity. Those endpoints must not be treated as secure multi-user account services or exposed as such in a public deployment.

The goal is to introduce one authenticated identity boundary shared by the web, Android and iOS clients, then make every private record access depend on the authenticated principal rather than a caller-selected owner ID.

## Security invariants

1. The server derives the user/tenant identity from a verified credential. A request body, query parameter, URL path or client-side state must never be accepted as proof of ownership.
2. Every private database read and write is scoped by the authenticated principal at the storage/query boundary.
3. A user cannot enumerate another user's projects, notes, alerts, bet-slip submissions, risk records, devices or preferences by changing an identifier.
4. Provider API keys, bookmaker credentials, signing keys and third-party tokens remain server-side and are never returned by API responses.
5. Authentication failures, authorisation failures, validation failures and provider failures have distinct, non-sensitive error responses.
6. Audit events record security-relevant actions without recording passwords, bearer tokens, refresh tokens, raw booking codes or unnecessary personal data.
7. Public discovery endpoints expose only deliberately approved, non-user-specific information.

## Endpoint classification

### Public, read-only candidates
- Health and version metadata.
- The public client bootstrap capability contract.
- Publicly approved market taxonomy definitions.
- Bookmaker directory summaries and reviewed public operator metadata.

Each endpoint must be reviewed for accidental disclosure before public deployment. Provider coverage and integration status must distinguish observed data from verified access and licensed redistribution.

### Authenticated user endpoints
- Workspaces, projects, notes and watchlists.
- Alert rules, alert history and notification preferences.
- User-entered risk/exposure records.
- Bet-slip text/image submissions and private review history.
- Device registration and user-specific settings.

These endpoints must use the authenticated principal. Remove caller authority from owner_id parameters; if a compatibility field remains temporarily, reject mismatches and ignore it as an authority source.

### Privileged operator endpoints
- Provider credential configuration and integration controls.
- Provider-source identity verification and bookmaker directory mutations.
- Canonical event, market, selection and settlement mapping approvals.
- Administrative audit-log access and data-retention operations.

These require explicit role-based authorisation, stronger audit coverage and, where appropriate, separate administrative credentials.

## Authentication design decisions

- Use a maintained password-hashing implementation (Argon2id) with configurable parameters and rehash-on-login support. Never store plaintext passwords or reversible password encryption.
- Use short-lived access credentials and rotating, revocable refresh sessions. Store only a cryptographic hash of refresh tokens server-side.
- Keep signing keys in deployment secrets, support key rotation with key identifiers, and fail closed when production secrets are missing.
- Prefer secure, HttpOnly, SameSite cookies for browser sessions with CSRF protection on state-changing requests. Native apps use platform secure storage and the same server-side session lifecycle.
- Require verified email before enabling sensitive account workflows. Password reset and email verification tokens are single-use, short-lived, stored hashed and never logged.
- Rate-limit registration, login, password reset, refresh and other abuse-sensitive operations. Avoid account-enumeration responses.
- Revoke refresh sessions on logout, password reset, account disablement and suspicious session events.
- Do not implement custom cryptography or invent a home-grown token format.

The implementation must select maintained libraries and pin compatible versions during the coding phase. A managed identity provider may be evaluated later, but the core product must not require paid LLM or AI services for authentication.

## Tenant-aware data migration

Before exposing private endpoints to multiple users:
1. Add a stable internal user ID and account status model.
2. Add explicit user_id ownership columns and indexes to every private record table.
3. Define migration treatment for existing local/demo records; do not silently assign them to a real account.
4. Update storage methods so ownership filters are mandatory arguments, not optional route-level filters.
5. Update API routes to derive ownership from the authenticated principal.
6. Add tests for cross-user reads, updates, deletes, identifier guessing, unauthenticated access and role escalation.
7. Add account export/deletion and retention workflows.
8. Verify backup/restore and migration rollback procedures.

## Required security tests

- No unauthenticated access to private endpoints.
- User A cannot read, update or delete User B's resources even with a known resource ID.
- Caller-supplied owner IDs cannot override the authenticated principal.
- Expired, malformed, revoked and rotated credentials are rejected.
- Refresh-token replay is rejected and triggers session revocation.
- CSRF protection applies to cookie-authenticated state changes.
- Rate limits and generic authentication responses resist brute force and account enumeration.
- Logs and error bodies never contain secrets, passwords, access tokens, refresh tokens or source booking codes.
- Role checks protect all administrative mutation and audit-read routes.

## Release gate

Do not describe the platform as a secure multi-user service, enable public account creation, or publish authenticated private workflows until the invariants and required security tests pass. The public client bootstrap endpoint must remain limited to non-sensitive capability metadata.