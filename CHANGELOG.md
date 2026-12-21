# Changelog

All notable changes are listed here. Versions follow
[Semantic Versioning](https://semver.org/). Each section is also the release
note on GitHub.

## [1.3.1] - 2026-12-21

### Fixed
- The Overview and Reports pages now update by themselves: when you return to
  the page, and every 15 seconds while you use it. Before, new requests appeared
  only after a reload. A page left alone for 15 minutes stops updating until you
  come back.
- The Overview no longer says that a changed tool is blocked after you have
  approved its new version. The audit trail still shows what happened.
- Demo: `rug-pull` works again after you approve the changed tool. Before, it
  stopped with "the changed tool should be quarantined".

## [1.3.0] - 2026-12-20

### Changed
- **The number of active agents is now limited by your plan** (ADR 0017). The
  trial allows 50 agents for 30 days, and a license key allows what your plan
  states. Without a license, 3 agents keep running for personal,
  non-commercial use.
- When a trial or license ends, you get 14 days' notice. Then agents above the
  limit are paused: their calls are refused and audited. Nothing is deleted.
- License version 1.3: personal use is free for up to 3 active agents. Prices
  are unchanged, and any plan may have several of your own organizations.

### Added
- **License page** in the console: see your plan, paste a license key, and choose
  which agents keep running. `python -m app.cli.license` does the same on the
  server. Keys are checked on your server, and nothing is sent to us.
- **Download CSV** on the Audit page: one readable table with agent and tool
  names and an explanation of each refusal. NDJSON stays for log systems.
- The console shows the version you run, with a link to the latest release. The
  gateway still never contacts us or checks for updates by itself.
- [Upgrade guide](docs/upgrading.md): backing up, upgrading and going back a
  version with Docker Compose.

### Upgrading from 1.2
- **Back up the database first.** Migration `0012_license_state` adds a table and
  a column. To go back to 1.2, restore the backup.
- If you already have active agents, a full 30-day trial starts when you
  upgrade. No agent is paused by the upgrade itself.
- `POST /agents/{id}/activate` can now answer `409 AGENT_LIMIT_REACHED`, and the
  tool dry run also returns `agent_paused`.

## [1.2.2] - 2026-12-20

### Changed
- **Proposals have a clear Accept.** The page only labelled Reject; accepting
  was a form called "Propose version". It now says Accept, and shows the three
  steps to make a tool live: accept, approve, activate.
- When an approved tool changes, its operation, resource type and ID location
  are filled in from the version in use, so a review doesn't retype them.
- Accepting a definition with serious review flags shows a warning first.

### Upgrading from 1.2.1
- No database or settings changes. `GET /tools/{id}/versions/{version_id}` also
  returns `access`, with the permission and resource type of its operation.

## [1.2.1] - 2026-12-20

### Changed
- **The repository and container image are now called `zevyx`** (ADR 0016).
  - Repository: `https://github.com/ARYAN-SUJAY-Tech/zevyx`
  - Image: `ghcr.io/aryan-sujay-tech/zevyx`
  - Website: `https://aryan-sujay-tech.github.io/zevyx/`
- The Helm chart, settings, metrics and credential prefixes keep their names.

### Upgrading from 1.2.0
- No database or settings changes, and no change in behavior.
- If you set `ASG_IMAGE` in `.env`, or `image.repository` in your Helm values,
  change it to the new image name. New releases are published only there.
- If you verify signatures, use the new repository name for 1.2.1 and later
  (see `SECURITY.md`).

## [1.2.0] - 2026-12-19

The product is now called **ZEVYX**.

### Added
- **Reports.** A new console page charts what was allowed, blocked and held for
  review over the last 24 hours, 7, 30 or 90 days. It shows the agents and
  tools involved, why calls were refused, and approvals and grants that
  changed. Print it or save it as a PDF to share, or download the figures as
  CSV. Every role can read it.
- `GET /api/v1/audit-events/summary` returns the same figures. They are counted
  from the audit trail on each request, so a report always matches it.
- The Overview page shows the last 7 days as a chart.

### Changed
- **New name, same product.** AI Agent Security Gateway is now ZEVYX. The
  repository, container image, Helm chart, settings, metrics and credential
  prefixes keep their names, so nothing in your setup needs to change (ADR
  0014).
- The console has a new design with light and dark themes. It follows your
  system setting until you choose one.
- License 1.2 changes only the product's name. The terms are the same as 1.1.

### Upgrading from 1.1
- No database or settings changes.
- The MCP server now introduces itself to clients as `ZEVYX`. Change any check
  that compares that name.

## [1.1.1] - 2026-12-19

### Fixed
- **Every refused tool call is now in the audit trail.** In earlier releases,
  calls to a quarantined, disabled or unknown tool were correctly blocked, but
  the attempt was not recorded. Each is now a denied `authorization.decision`
  with the reason (`TOOL_QUARANTINED`, `TOOL_DISABLED`, `UPSTREAM_DISABLED`,
  `TOOL_NOT_ACTIVATED` or `TOOL_UNKNOWN`) and the requested tool name. The
  agent still gets the same answer in every case.

### Changed
- The console explains reasons and review flags in plain language. The exact
  code is still shown next to reasons, and on hover for flags.
- The demo checks that each decision it shows is in the audit trail.

### Upgrading from 1.1.0
- No database or settings changes. Alerts that count denied
  `authorization.decision` events may see more of them.

## [1.1.0] - 2026-12-19

Much easier to try, set up and connect.

### Added
- **One-command demo.** `docker compose -f compose.demo.yaml run --rm demo`
  starts the gateway with sample tools, shows an allowed and a blocked call,
  and prints a console login. `demo rug-pull` shows a changed tool being
  quarantined. It needs only Docker and that one file.
- **Guided install.** `./setup.sh` asks for your domain, tool servers and
  email, writes `.env` with random secrets, starts the gateway and creates the
  first owner.
- **Built-in administrator sign-in (ADR 0013).** Set `ADMIN_LOGIN=local` to use
  email and password accounts instead of an identity provider.
  - Invite people from the Team page with a one-time temporary password.
  - `python -m app.cli.local_admin` creates owners and resets passwords.
  - SSO (`ADMIN_LOGIN=oidc`) is unchanged and stays the default.
- **Connection code in the console.** After issuing an agent credential, copy
  ready-made code for Python, JSON-configured MCP clients or Claude Code.

### Fixed
- On Compose, changing `UPSTREAM_ALLOWED_DESTINATIONS` and running
  `docker compose up -d` now also restarts the egress proxy. Before, the proxy
  kept refusing the new destination until it was restarted by hand.

### Changed
- **License 1.1 and plans.** Free without limits for personal use, development
  and testing. Commercial production use has a 30-day free trial, then needs a
  paid plan. This replaces the free production tier of 1.0. Release 1.0.0
  keeps its own terms.

### Upgrading from 1.0
- Migration `0011_local_admin_login` adds two tables. Compose and Helm apply
  it automatically.
- No settings change: existing installs keep signing in with OIDC.
- Read the new license terms before upgrading a commercial installation.

## [1.0.0] - 2026-12-17

First generally available release.

### Added
- **HTTPS for single-server installs.** `compose.tls.yaml` adds Caddy, which
  obtains and renews certificates automatically.
- **Automatic migrations on Compose.** A one-shot `migrate` service runs
  before the gateway starts, on install and on every upgrade.
- **Run a signed release image with Compose.** Set `ASG_IMAGE`, then
  `docker compose pull && docker compose up -d --no-build`.
- **Production mode on Compose.** `APP_ENV`, `MCP_ALLOWED_HOSTS`,
  `MCP_ALLOWED_ORIGINS` and `GOVERNANCE_SEPARATE_APPROVER` are now set from
  `.env`.
- **External Vault with Compose.** `VAULT_EGRESS=proxy` routes Vault traffic
  through the egress proxy, which allows exactly the `VAULT_ADDR` origin.
- A complete, commented `.env.example`.
- `LICENSE` (source-available: free for evaluation and small production use;
  commercial license above that), `SECURITY.md` and this changelog.

### Fixed
- **MCP host allowlist behind TLS.** `MCP_ALLOWED_HOSTS` entries now match
  with or without the default port. Before, `gateway.example.com:443` (as
  previously documented) rejected every real HTTPS request with
  `421 Invalid Host header`, because clients omit `:443`.

### Changed
- **The release workflow runs the full CI suite before publishing**, and
  creates a GitHub Release with these notes.
- The README is now a product overview; engineering notes moved to
  `docs/development.md`.

### Upgrading from 0.9
- No database changes. On Compose, `docker compose up -d --build` now applies
  migrations itself.
- If you set `MCP_ALLOWED_HOSTS` to `host:443`, it now also matches `host`.
  No action is needed.

## [0.9.0] - 2026-12-17 (not published)

### Added
- Admin web console at `/admin`:
  - onboarding, digest-bound approval and version lifecycle;
  - agents, credentials and grants;
  - audit search and export;
  - team management.
- Console sign-in uses OIDC Authorization Code + PKCE as a public client,
  under a strict CSP (ADR 0012).

## [0.8.0] - 2026-12-09 (not published)

### Added
- Team management API, with anti-escalation rules and last-owner protection.
- Audit search, and NDJSON export for SIEMs.
- Self-bootstrapping evaluation Vault (`compose.vault.yaml`).
- Hardened Helm chart with NetworkPolicy-enforced egress.
- Signed multi-arch release images with SBOM and provenance.

## [0.7.0 and earlier] - 2026

- **M8:** upstream credentials from Vault, bound to tenant and destination; a
  circuit breaker; private CAs.
- **M7:** control plane and tool governance: definition pinning, review
  flags, version lifecycle, drift quarantine.
- **M6:** MCP data plane with bounded responses, enforced egress, and outcome
  semantics.
- **M1–M5:** foundation, schema, agent identity, tenant isolation,
  authorization engine.
