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
  export NDJSON to your SIEM.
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
| **Personal, development and testing** | No limit | Free |
| **Starter** | Up to 10 | $29 per month |
| **Growth** | Up to 50 | $99 per month |
| **Business** | More than 50, or several organizations | From $299 per month: [contact us](mailto:aryan.sujay.office@gmail.com) |

- **Businesses get a 30-day free trial** in production, with no sign-up. After
  that, production use needs a paid plan.
- These are launch prices. If you subscribe now, you keep your price.
- Offering the gateway to third parties as a hosted service needs a separate
  agreement.

**To subscribe or ask a question,** email
[aryan.sujay.office@gmail.com](mailto:aryan.sujay.office@gmail.com) with your
company name and roughly how many agents you run.

## Security

Report vulnerabilities privately: see [SECURITY.md](SECURITY.md).
Release images are signed with Sigstore cosign and carry an SBOM and build
provenance.
