# Accounts, credentials and owner actions

This checklist distinguishes accounts that are already available, accounts needed to connect real data, and accounts needed only for public release. Creating an account does not itself grant API access or commercial data rights.

## Already available

- **GitHub:** the repository `vicky-jr/Football-intel` is connected and accessible. No new GitHub account is needed. Repository secrets can be managed under Settings → Secrets and variables → Actions.
- **Local app accounts:** the application has its own sign-in/registration system. These are Football Intel user accounts, not bookmaker accounts.

## Data-provider accounts to obtain

### 1. Sportradar — priority global source

- Create a Sportradar developer/account relationship and request an Odds Comparison API key.
- Ask Sportradar Support which access tier is provisioned, whether OC Core is enabled, and what Nigeria/Africa bookmakers, sports, pre-match/live packages and market families are included.
- Confirm in writing the permitted use for storage, historical analysis, model training, displaying odds to end users and commercial redistribution.
- For the access-check workflow, add a GitHub Actions repository secret named `SPORTRADAR_ODDS_API_KEY`.
- Run **Actions → Check Sportradar account access**. Do not treat a successful key check as proof of OC Core or full global coverage.

### 2. OddsRelay — priority Nigeria source

- Create an OddsRelay account and obtain its evaluation/trial API key.
- The provider advertises a limited trial, but its terms distinguish evaluation from business/end-user use. Obtain written confirmation of the permitted evaluation scope and an Enterprise Order or other written permission before production use.
- Add `ODDSRELAY_API_KEY` as a GitHub Actions secret for the account-access check and as a server-side deployment secret only when authorised.
- Run **Actions → Check OddsRelay account access**, selecting region `ng`.
- Use the free quote/estimate command before any raw-board collection. Raw-board requests consume tokens. Do not expose trial data to app users without the correct rights.

### 3. The Odds API — supplementary international source

- Create an account and obtain an API key.
- Its public region catalogue does not include Nigeria, so this is not a substitute for the Nigeria feed. It can provide supplementary international comparison data.
- The documented free Starter plan has a limited monthly credit quota. Sports-catalogue discovery is free; current-odds requests consume credits according to markets × regions.
- Add `THE_ODDS_API_KEY` as a GitHub Actions secret or server/deployment secret, then run **Actions → Check The Odds API account access**. This check reads the free sports catalogue only and does not request bookmaker odds. Approve a small quota ceiling before any odds request.

### 4. Direct bookmaker agreements — later, only for coverage gaps

For 1xBet, PariPesa, Bet9ja, SportyBet and other priority operators not adequately covered by authorised aggregators, request official API/partner access and written data-use permission from each operator. Do not give Football Intel your bookmaker login passwords. Do not use private endpoints or bypass regional, login or bot protections.

## Accounts needed for hosting and public release

### Hosting account — needed before a live deployment

Choose a cloud host or VPS that supports a persistent data volume, HTTPS, environment secrets, backups and scheduled maintenance. The current container uses SQLite and must keep its data on persistent local storage; do not use an ephemeral container filesystem or multiple replicas sharing a SQLite file. The project has a Docker image and local Compose setup, but no hosting account or live deployment has been provisioned.

### Domain name — optional initially

A custom domain is not needed for local testing. It is recommended before inviting public users. DNS must point to the selected host and HTTPS must be enabled before secure production sign-in.

### Google Play and Apple Developer — only for native app-store distribution

The installable PWA can be tested from a phone browser without store accounts. Native Android/iOS applications and store submissions are not complete yet. If you want public store distribution, the account owner will need a Google Play Console developer account and an Apple Developer Program membership, with identity/business verification and applicable fees. These must be created in your own legal name or company identity; I cannot complete those identity checks.

### Payment processor — only if/when subscriptions are added

No payment processor is required for the current research build. If subscriptions or paid plans are approved later, the business owner will need a suitable provider account (for example, a Nigeria-supported payment provider) and completed business/KYC verification.

### External AI accounts — optional, not a blocker

The current architecture can continue with deterministic models, open-source/local models and free-tier options. No paid Claude, Gemini, Grok, Mistral or Perplexity API accounts are required to keep building. A local Ollama installation is optional and requires a server with enough memory/compute.

## What I need you to do, and when

**Not required immediately:** do not send passwords, API keys, identity documents, payment-card details or bookmaker credentials in this chat.

When we reach live-data validation, create the provider accounts above and add keys directly to GitHub Actions secrets or the deployment platform's secret manager. Then run the documented access-check workflows and tell me only the non-secret result (for example, whether authentication succeeded and which access tier was returned).

Before public launch, choose the hosting account and domain, complete owner-account bootstrap, and decide whether you want app-store distribution. Any provider contract, payment, identity verification or legal acceptance must be completed by you or an authorised representative.

## Current state

- GitHub repository access: available.
- Container deployment files: merged; image build verified in CI.
- Sportradar, OddsRelay and The Odds API adapters: implemented and tested with mocked responses.
- Live provider credentials/entitlements: not yet verified by a live authenticated scan.
- Production hosting/domain: not provisioned.
- Native Android/iOS store applications: not complete.
