# Getting started

For the platform or security engineer deploying ZEVYX, the AI agent
security gateway. By the end, an AI agent will call an approved tool through the
gateway, authorized per resource, with a full audit trail, while the tool's
API key stays in your Vault.

> **Just evaluating?** The [one-command demo](../README.md#try-it-in-a-few-minutes)
> runs everything on your computer with sample tools. It needs only Docker.

## 1. What you deploy

```
AI agent ──(MCP + agent credential)──► Gateway ──► egress proxy ──► approved MCP servers
                                          │                          (with credentials from your Vault)
admins ──(built-in login or SSO)────────► │
                                          └── PostgreSQL (configuration + append-only audit)
```

You need:
- PostgreSQL 15 or later (included with Docker Compose);
- optionally, an OIDC identity provider for administrators (Okta, Microsoft
  Entra ID, Keycloak, Auth0 and others); without one, use the built-in login;
- optionally, HashiCorp Vault for the API keys of the tools the gateway
  calls.

## 2. Deploy

| Where | How |
|---|---|
| Single server | Docker Compose, below. |
| Kubernetes | Helm chart: [deploy-kubernetes.md](deploy-kubernetes.md) |

**Docker Compose** (any Linux server with Docker 24 or later):

```bash
git clone https://github.com/ARYAN-SUJAY-Tech/zevyx.git asg && cd asg
./setup.sh
```

For a public server, first point a domain name at it and open ports 80 and
443. The script asks for the domain, the tool servers and your email. It then
writes `.env` with random secrets, starts the signed release image and prints
a temporary password. Sign in at `https://<domain>/admin`, choose a new
password, and continue with [section 5](#5-keep-tool-credentials-in-vault).

To allow another tool server later, add its address to
`UPSTREAM_ALLOWED_DESTINATIONS` in `.env`, then run
`docker compose up -d`.

### Manual setup

Use this instead of `setup.sh` to build from source or to control every
setting.

```bash
cp .env.example .env        # then edit: see below
docker compose up -d --build
```

In `.env`, set:
- `POSTGRES_PASSWORD`;
- for production, also `APP_ENV=production`, `MCP_CURSOR_SECRET`
  (`openssl rand -hex 32`), and your public host name in
  `MCP_ALLOWED_HOSTS` and `MCP_ALLOWED_ORIGINS`.

Migrations run automatically before the gateway starts, and on every upgrade
(see [Upgrading](upgrading.md)).
Without HTTPS, the gateway listens on `127.0.0.1:8000` only.

**HTTPS on a public server.** Point a DNS name at the server, open ports 80
and 443, set `ASG_DOMAIN` in `.env`, then start with the HTTPS overlay. Caddy
obtains and renews the certificate automatically.

```bash
docker compose -f compose.yaml -f compose.tls.yaml up -d --build
```

To use your own load balancer or reverse proxy instead, forward it to
`127.0.0.1:8000`.

**Signed release image.** To run a published release instead of building
from source, set `ASG_IMAGE` and start without building:

```bash
docker compose pull && docker compose up -d --no-build
```

Check egress enforcement once the stack is running:

```bash
docker compose exec -T api python - < deploy/egress/verify_egress.py   # every line PASS
```

The allowed-destination line passes only if that host resolves in DNS.

## 3. Choose how administrators sign in

| `ADMIN_LOGIN` | Use it when |
|---|---|
| `local` (what `setup.sh` sets) | You have no identity provider, or want to start quickly. Email and password accounts, stored in your database. |
| `oidc` (the default without `setup.sh`) | Your company uses SSO. Recommended for larger teams: you get MFA and central offboarding from your provider. |

With `local`, skip to [section 4](#4-create-the-first-owner-and-your-team).
Built-in accounts have no MFA; see the
[security notes](security-model.md#release-11-threat-model-notes-built-in-sign-in-and-demo).

### Connect your identity provider (`oidc`)

The gateway validates RS256 tokens issued by your identity provider. Set three
values, as environment variables or Helm `oidc.*`:

| Setting | Meaning |
|---|---|
| `ADMIN_OIDC_ISSUER` | The exact `iss` claim of your tokens |
| `ADMIN_OIDC_AUDIENCE` | The `aud` claim. Create an application or API for the gateway; usually this is its client ID or API identifier. |
| `ADMIN_OIDC_JWKS_URL` | Your provider's signing-key (JWKS) URL |

Common values (confirm them in your provider's console):

| Provider | Issuer | JWKS URL |
|---|---|---|
| Okta (custom authorization server) | `https://<your-domain>/oauth2/<server-id>` | `<issuer>/v1/keys` |
| Microsoft Entra ID (v2 tokens) | `https://login.microsoftonline.com/<tenant-id>/v2.0` | `https://login.microsoftonline.com/<tenant-id>/discovery/v2.0/keys` |
| Google | `https://accounts.google.com` | `https://www.googleapis.com/oauth2/v3/certs` |
| Keycloak | `https://<host>/realms/<realm>` | `<issuer>/protocol/openid-connect/certs` |
| Auth0 | `https://<tenant>.auth0.com/` | `<issuer>.well-known/jwks.json` |

Your provider's `/.well-known/openid-configuration` document lists the exact
`issuer` and `jwks_uri`. Copy them from there.

**Admin console.** To use the web console at `https://<host>/admin`, also
create a single-page-app client in your provider and set
`ADMIN_UI_CLIENT_ID`. The steps for each provider are in
[admin-ui.md](admin-ui.md). Google can't be used directly by the console;
broker it through Keycloak or Auth0.

## 4. Create the first owner and your team

**Built-in accounts (`ADMIN_LOGIN=local`).** `setup.sh` has already created the
owner. Otherwise, run once:

```bash
docker compose exec api python -m app.cli.local_admin create-owner \
  --organization "Acme" --email "owner@acme.example"
```

Invite the rest of the team from the console's **Team** page. Each new person
gets a temporary password, shown once and valid for 7 days. Send it to them
privately; they choose their own at first sign-in. To reset one:
`python -m app.cli.local_admin reset-password --email <email>`.

**Your identity provider (`ADMIN_LOGIN=oidc`).** Run once, from a gateway
container. `--issuer` must equal
`ADMIN_OIDC_ISSUER`, and `--subject` must be the owner's `sub` claim:

```bash
docker compose exec api python -m app.cli.bootstrap_organization \
  --name "Acme" --slug acme --issuer "https://idp.example.com/" \
  --subject "<owner sub claim>" --email "owner@acme.example"
```

Call the API with the owner's token:
- send `Authorization: Bearer <token>`;
- send `X-Organization-ID: <organization id>`; `GET /api/v1/me` returns it.

Then invite the rest of the team, from the console's **Team** page or the API:

```http
POST /api/v1/memberships
{"subject": "<sub claim>", "role": "operator", "email": "dev@acme.example", "reason": "Tool approver"}
```

| Role | Can |
|---|---|
| `owner` | Everything, including managing owners and admins |
| `admin` | Register upstreams and tools, propose versions, manage agents, grants and credentials, invite operators and auditors |
| `operator` | Approve, activate and roll back tool versions; disable a tool or upstream in an emergency |
| `auditor` | Read everything and export the audit trail |

The last active owner can't be removed or demoted. Disabling a membership
takes effect on that person's next request.

## 5. Keep tool credentials in Vault

The gateway stores only a *reference* to each secret; agents never see the
value.
- **Your own Vault (production):** follow the runbook section "Upstream
  credentials". In short: a KV v2 mount, a read-only policy on
  `secret/data/asg/*`, and a token file for the gateway. With Compose:
  1. In `.env`, set `SECRET_PROVIDER=vault`, `VAULT_ADDR=https://...`,
     `VAULT_TOKEN_FILE=/run/secrets/vault-token` and `VAULT_EGRESS=proxy`.
     The gateway has no direct internet route, so Vault traffic goes through
     the egress proxy, which allows exactly that origin.
  2. Mount the token file in a `compose.override.yaml` next to
     `compose.yaml`; Compose loads that file automatically:

     ```yaml
     services:
       api:
         volumes:
           - /etc/asg/vault-token:/run/secrets/vault-token:ro
     ```

  3. Make the file readable by UID 10001, the gateway's user.
  4. Vault must have a public address: the egress proxy refuses private
     ranges. For a Vault on a private network, use Kubernetes, where a
     NetworkPolicy allows its CIDR directly.
- **Evaluation Vault (Compose):**
  1. Start it with `docker compose -f compose.yaml -f compose.vault.yaml up --build -d`.
     It initialises itself, stores data persistently and configures the
     gateway.
  2. Store a secret; you are prompted for the value:

     ```bash
     deploy/vault/put-secret.sh asg/<organization-id>/billing token
     ```

  3. Optionally, open the UI at `http://127.0.0.1:8200`. Get the sign-in
     token with `deploy/vault/root-token.sh`.

## 6. Onboard a tool

The full API walkthrough is in [control-plane.md](control-plane.md). The order:
1. `POST /api/v1/upstream-servers`: register the MCP server. Its origin must
   be listed in `UPSTREAM_ALLOWED_DESTINATIONS`.
2. `PUT /api/v1/upstream-servers/{id}/credential`: bind its API key by
   reference, for example `vault:asg/<org>/billing#token`.
3. `POST …/enable`, then `POST …/discover-tools`. Review the proposals' flags
   and diffs.
4. `POST /api/v1/tools`, then `POST /tools/{id}/versions` (an admin
   proposes), then `…/approve` (an operator, quoting the digest), then
   `…/activate`.
5. Create an agent and a credential (`POST /api/v1/agents`,
   `…/credentials`, `…/activate`), then grant it resources
   (`POST /api/v1/agents/{id}/grants`).
6. Check a call before it happens with `POST /api/v1/tools/{id}/dry-run`.

## 7. Connect an AI agent

The console shows this code, filled in, when you issue an agent credential
(**Agents**, then the agent).

Agents use the standard MCP Streamable HTTP transport at `https://<gateway>/mcp/`
with the agent credential as a bearer token. Any MCP client that can send a
custom `Authorization` header works. Python example with the official SDK:

```python
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

http = httpx2.AsyncClient(headers={"Authorization": "Bearer asg_live_..."})
async with http, Client(streamable_http_client("https://gateway.example.com/mcp/", http_client=http)) as client:
    tools = await client.list_tools()          # only what this agent may use
    result = await client.call_tool("billing.invoice_read", {"invoice_id": "inv-1"})
    print(result.meta["io.asg/correlationId"])  # look this up in the audit trail
```

Agents see only the tools they are granted. Denied and unknown tools look the
same to them.

## 8. Watch what happens

```http
GET /api/v1/audit-events?correlation_id=<id from a tool result>
GET /api/v1/audit-events?event_type=tool.&outcome=unknown
GET /api/v1/audit-events/export?since=2026-12-01T00:00:00Z     (NDJSON, for your SIEM; add &format=csv for a spreadsheet)
```

Operational alerts are listed in [operations/runbook.md](operations/runbook.md).

## 9. Before go-live

- [ ] `APP_ENV=production`. Startup refuses unsafe settings and tells you
      which one.
- [ ] TLS in front of the gateway (`compose.tls.yaml`, or your own proxy).
      Set `MCP_ALLOWED_HOSTS` to the host name clients use, e.g.
      `["gateway.acme.example"]`, and `MCP_ALLOWED_ORIGINS` to
      `["https://gateway.acme.example"]`.
- [ ] `MCP_CURSOR_SECRET` is set (32 characters or more) and identical on
      every replica.
- [ ] Separate database roles: a migration owner, plus a runtime role without
      UPDATE or DELETE on `audit_events`.
- [ ] `verify_egress.py` passes from inside the gateway.
- [ ] Vault policy is read-only on the gateway's path; the token comes from a
      file.
- [ ] Back up PostgreSQL, which holds your configuration and audit trail.
