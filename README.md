# ZEVYX

[Website](https://aryan-sujay-tech.github.io/zevyx/) ·
[Try it](#try-it-in-a-few-minutes) · [Plans](#plans)

**Control what your AI agents can do with your tools.** ZEVYX is a self-hosted
security gateway between AI agents and MCP tool servers. Every tool call is authenticated,
authorized per resource and recorded in the audit trail before it runs. The
tools' API keys stay in your Vault, never in the agent.

```
AI agents ──(MCP + agent credential)──► Gateway ──► egress proxy ──► approved MCP servers
                                           │                          (credentials from your Vault)
admins ──(web console, SSO optional)─────► │
                                           └── PostgreSQL (configuration + append-only audit)
```

## Why

Giving an agent a tool usually means giving it an API key and hoping.
Prompt injection, a tool definition that changes silently ("rug pull"), or one
over-broad key can make an agent read or change data it was never meant to
touch, with nothing to show what happened. The gateway closes those gaps
without tying you to an agent framework.

## What you get

- **Per-agent identity.** Agents authenticate with their own revocable
  credentials. Inbound credentials are never forwarded to tools.
- **Per-resource authorization.** Grants name a tool and the resources it may
  touch: either listed IDs, or a namespace such as `customers/acme`. Default
  deny, and an explicit deny always wins. Every call is checked again.
- **Audit before execution.** Each decision is committed before the tool
  runs; if the audit write fails, nothing runs. Search by correlation ID, or
  export CSV for people and NDJSON for your SIEM.
- **Tool governance.**
  - Discovered tools are untrusted proposals until an operator approves the
    exact definition, pinned by digest.
  - Descriptions are flagged for injection patterns and look-alike names.
  - Drift is quarantined automatically.
  - High-risk tools require a separate approver.
- **Credentials stay in your Vault.** Bearer, API-key header or OAuth 2.0
  client credentials, bound to one tenant and one exact destination. Agents
  never see them.
- **Enforced egress.** The gateway can reach only approved destinations,
  enforced at the network layer by a dedicated proxy.
- **Multi-tenant teams.** Owners, admins, operators and auditors. Sign in with
  built-in accounts, or with SSO through your OIDC provider (Okta, Entra ID,
  Auth0, Keycloak and others).
- **Reports.** See what was allowed, blocked and held for review over time, by
  agent and by tool, then print it, save it as a PDF or download CSV.
- **Web console** at `/admin`, alongside a complete REST API.
- **Framework-independent.** Any MCP client that supports Streamable HTTP and
  a bearer token works.

## Try it in a few minutes

Watch the [one-minute story](https://aryan-sujay-tech.github.io/zevyx/#story) or the
[90-second demo](https://aryan-sujay-tech.github.io/zevyx/#video) first if you like.

You need only [Docker](https://docs.docker.com/get-started/get-docker/):

```bash
curl -fsSLO https://raw.githubusercontent.com/ARYAN-SUJAY-Tech/zevyx/main/compose.demo.yaml
docker compose -f compose.demo.yaml run --rm demo
```

It starts the gateway with a sample tool server, then acts as an AI agent: one
invoice is allowed, another is blocked. It prints a login for the web console.
Then see a tool change after approval, and get blocked:

```bash
docker compose -f compose.demo.yaml run --rm demo rug-pull
docker compose -f compose.demo.yaml down -v      # remove everything
```

The demo listens on your computer only, and its login is public: never use it
for real data.

## Set it up for real

On a Linux server with Docker, one script asks for your domain, tool servers
and email, then starts the gateway with HTTPS. You don't need an identity
provider.

```bash
git clone https://github.com/ARYAN-SUJAY-Tech/zevyx.git asg && cd asg
./setup.sh
```

| | |
|---|---|
| **Deploy on a server** (Docker Compose, automatic HTTPS) | [docs/getting-started.md](docs/getting-started.md) |
| **Deploy on Kubernetes** (Helm, NetworkPolicy, signed images) | [docs/deploy-kubernetes.md](docs/deploy-kubernetes.md) |
| **Use your own SSO** for administrators | [docs/admin-ui.md](docs/admin-ui.md) |
| **Work on the code** (local stack with a test identity provider) | [dev/README.md](dev/README.md) |

When you issue an agent credential, the console shows ready-made code for
Python, JSON-configured MCP clients and Claude Code. For example:

```python
http = httpx2.AsyncClient(headers={"Authorization": "Bearer asg_live_..."})
async with http, Client(streamable_http_client("https://gateway.acme.example/mcp/", http_client=http)) as client:
    tools = await client.list_tools()      # only the tools this agent is granted
```

## Documentation

- Operating it:
  - [Getting started](docs/getting-started.md)
  - [Upgrading](docs/upgrading.md), backups and going back a version
  - [Licensing](docs/licensing.md): the trial, license keys and agent limits
  - [Configuration reference](docs/configuration.md)
  - [Operator runbook](docs/operations/runbook.md), including known
    limitations
  - [Control plane: onboarding tools](docs/control-plane.md)
- Design:
  - [Security model](docs/security-model.md)
  - [Architecture decisions](docs/adr/)
  - [All documentation](docs/README.md)
- Contributing: [Development notes](docs/development.md)
- Release history: [CHANGELOG.md](CHANGELOG.md)

Releases before 1.2.0 were called AI Agent Security Gateway. The repository
and image moved to the new name in 1.2.1; chart and setting names are unchanged.

## Plans

Source-available under the [ZEVYX License](LICENSE).
Every plan has every feature, and there is no charge per tool call.

| Plan | Active agents | Price |
|---|---|---|
| **Trial** | Up to 50 | Free for 30 days |
| **Personal**, for non-commercial use | Up to 3 | Free |
| **Starter** | Up to 10 | $29 per month |
| **Growth** | Up to 50 | $99 per month |
| **Business** | More than 50, or running it for your clients | From $299 per month |

- **The trial needs no sign-up.** It starts with your first active agent.
- An *active agent* is one agent identity that is switched on in ZEVYX, however
  many calls it makes. Use as many of your own organizations as you like.
- **When a trial or license ends**, you have 14 days to add a license. After
  that, 3 agents of your choice keep running, for personal use, and calls from
  the others are refused. Nothing is deleted, and a license starts them again at
  once.
- **Nothing is sent to us.** The gateway checks your license key on your own
  server.
- These are launch prices. If you subscribe now, you keep your price.

**To subscribe or ask a question,** email
[aryan.sujay.office@gmail.com](mailto:aryan.sujay.office@gmail.com) with your
company name and roughly how many agents you run. You get a key by email and
paste it on the console's License page. Details: [Licensing](docs/licensing.md).

## Security

Report vulnerabilities privately: see [SECURITY.md](SECURITY.md).
Release images are signed with Sigstore cosign and carry an SBOM and build
provenance.
