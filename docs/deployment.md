# Deployment and operations

## Container build

Requirements: Docker Engine with the Compose plugin.

```bash
cp .env.example .env
# Generate a private operator token; put it in .env:
openssl rand -hex 32
docker compose up --build -d
docker compose ps
docker compose logs -f football-intel
```

The local Compose configuration binds the application to port 8000 and stores SQLite data in the named `football_intel_data` volume. It sets secure cookies off only because the local example uses plain HTTP. Do not expose this configuration directly to the public internet.

## Production requirements

- Use a host with persistent disk/volume storage. The application currently uses SQLite; an ephemeral container filesystem will lose account, provider-scan and prediction records on redeploy.
- Put the service behind a correctly configured HTTPS reverse proxy. Set `FOOTBALL_INTEL_COOKIE_SECURE=true` and preserve the original HTTPS scheme when proxy headers are forwarded.
- Set `FOOTBALL_INTEL_ENV=production`, `FOOTBALL_INTEL_REQUIRE_AUTH=true`, and `FOOTBALL_INTEL_REGISTRATION_ENABLED=false` after the initial owner account is created.
- Generate `FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN` with a cryptographically secure random generator and store it only in the host's secret manager/environment. Never commit it or paste it into issue comments.
- Keep the database volume private. Back it up regularly and test restoration before upgrades.
- Configure log retention, resource monitoring, rate limits at the reverse proxy, alerting, and a documented recovery procedure.
- Do not run multiple application replicas against one SQLite file over network storage. A PostgreSQL migration is required before horizontal scaling.
- Verify provider data licences, bookmaker terms, geographic rights and user consent before enabling any commercial feed or third-party slip conversion.

## First account bootstrap

Self-registration is disabled by default in the production container. For a controlled first-user setup:

1. Deploy behind HTTPS with access restricted to the intended owner.
2. Temporarily set `FOOTBALL_INTEL_REGISTRATION_ENABLED=true` in the host environment and restart.
3. Create the owner account through the app's registration screen.
4. Immediately set `FOOTBALL_INTEL_REGISTRATION_ENABLED=false` and restart.
5. Sign in again and verify session revocation, account export and account deletion controls.

Do not leave public self-registration enabled unless abuse controls and support processes are ready.

## Provider credentials

Optional keys are listed in `.env.example`. A configured key is not evidence of a successful connection, an active subscription, commercial redistribution rights, or complete market coverage. Add credentials only after the user has created the relevant provider account, accepted its terms, and confirmed the plan permits the intended use. Store secrets in the deployment platform's secret manager rather than in Git.

## Release checklist

- CI passes on both supported Python versions.
- Container image builds and the health endpoint returns HTTP 200.
- Persistent data survives container recreation.
- HTTPS, secure cookies, authentication and CSRF protection are verified.
- Registration is closed after bootstrap.
- Database backup and restore are tested.
- Provider entitlements and data rights are documented per feed.
- No production prediction claims are made until prospective validation is sufficient.
