# Control plane: onboarding tools through the API (Milestone 7)

For administrators and integrators who onboard upstream MCP servers and tools.
Design rationale: [ADR 0010](adr/0010-control-plane-and-tool-definition-integrity.md).

## Try it locally

[`dev/README.md`](../dev/README.md) starts a development-only stack: the
gateway, a local OIDC issuer and a mock upstream that can "drift". It also has
a guided walkthrough that exercises every step below and checks each result.

## Conventions

- Authenticate with an administrator OIDC token (`Authorization: Bearer …`).
  Select the tenant with `X-Organization-ID`; it must match an active
  membership.
- Responses use `{"data": …}`; errors use `{"detail": {"code": …}}`.
- Every mutating request needs a JSON `reason`, which is stored in the audit
  trail.
- Upstreams and tools return an `ETag`. `PATCH` and state changes on them
  need `If-Match`: 428 if missing, 412 if stale.

## Routes

| Method | Path | Roles | Purpose |
|---|---|---|---|
| POST | `/api/v1/upstream-servers` | owner, admin | Register an upstream (starts `disabled`); destination validated |
| GET | `/api/v1/upstream-servers`, `/{id}` | all | List / read |
| PATCH | `/api/v1/upstream-servers/{id}` | owner, admin | Rename, or change the endpoint (only while disabled) |
| POST | `/api/v1/upstream-servers/{id}/enable` | owner, admin | Enable (destination re-validated) |
| POST | `/api/v1/upstream-servers/{id}/disable` | owner, admin, operator | Disable; blocks the next call |
| POST | `/api/v1/upstream-servers/{id}/revoke` | owner, admin | Terminal revocation |
| POST | `/api/v1/upstream-servers/{id}/discover-tools` | owner, admin | Discover now: records proposals, quarantines drifted versions |
| GET | `/api/v1/upstream-servers/{id}/credential` | all | Active binding's metadata (never the secret) |
| PUT | `/api/v1/upstream-servers/{id}/credential` | owner, admin | Bind or rotate a credential reference (`If-Match`); verified before saving |
| DELETE | `/api/v1/upstream-servers/{id}/credential` | owner, admin | Revoke (`If-Match`); takes effect on the next call |
| GET | `/api/v1/tool-proposals[?status=&upstream_server_id=]` | all | List proposals |
| GET | `/api/v1/tool-proposals/{id}` | all | Review: definition (untrusted), flags, diff |
| POST | `/api/v1/tool-proposals/{id}/reject` | owner, admin | Reject |
| POST | `/api/v1/tools` | owner, admin | Create a tool for an upstream tool name (starts `disabled`) |
| GET | `/api/v1/tools`, `/{id}` | all | List / read |
| PATCH | `/api/v1/tools/{id}` | owner, admin | Risk class, timeout |
| POST | `/api/v1/tools/{id}/enable`, `/disable` | owner, admin, operator | Enabling needs an active version |
| GET | `/api/v1/tools/{id}/versions`, `/{version_id}` | all | Versions; one version includes a diff against active |
| POST | `/api/v1/tools/{id}/versions` | owner, admin | Propose a version from a proposal |
| POST | `/api/v1/tools/{id}/versions/{vid}/approve` | owner, admin, operator | Approve (quote the digest) |
| POST | `/api/v1/tools/{id}/versions/{vid}/activate` | owner, admin, operator | Activate or roll back |
| POST | `/api/v1/tools/{id}/versions/{vid}/revoke` | owner, admin | Revoke; disables the tool if it was active |
| POST | `/api/v1/tools/{id}/dry-run` | all | Explain a call without contacting the upstream |
| POST | `/api/v1/agents/{id}/grants` | owner, admin | Scoped allow or deny grant |
| GET | `/api/v1/agents/{id}/grants` | all | List grants |
| DELETE | `/api/v1/agents/{id}/grants/{grant_id}` | owner, admin | Revoke; takes effect on the next request |
| GET | `/api/v1/memberships` | owner, admin, auditor | List administrators |
| POST | `/api/v1/memberships` | owner (any role); admin (operator or auditor only) | Invite by OIDC `sub` claim |
| PATCH | `/api/v1/memberships/{id}` | owner; admin (operators and auditors only) | Change role, or disable; the last active owner is protected |
| GET | `/api/v1/audit-events` | all | Search: `event_type` (a trailing `.` selects a family), `outcome`, `agent_id`, `tool_id`, `correlation_id`, `since`, `until`, `limit`, `cursor` |
| GET | `/api/v1/audit-events/summary?since=…&until=…` | all | Counts for reports: allowed, blocked and held for review per UTC day (per hour up to 48 hours), by agent, tool and reason; window of 92 days or less |
| GET | `/api/v1/audit-events/export?since=…&until=…` | owner, admin, auditor | NDJSON stream, oldest first, window of 31 days or less. `format=csv` returns a readable table |
| GET | `/api/v1/license` | any member | Plan, limit and this organization's paused agents |
| PUT | `/api/v1/license` | owner of every organization | Install a license key |
| POST | `/api/v1/agents/{id}/keep-running` | owner of every organization | Choose an agent to keep running above the limit |

## Walkthrough

```http
POST /api/v1/upstream-servers
{"name": "billing", "endpoint_url": "https://mcp.billing.example/mcp", "reason": "Onboard billing"}

POST /api/v1/upstream-servers/{id}/enable           If-Match: "1"
{"reason": "Vendor security review BIL-42 passed"}

POST /api/v1/upstream-servers/{id}/discover-tools
→ {"new_proposals": [...], "quarantined_versions": [], "complete": true}

GET /api/v1/tool-proposals/{proposal_id}
→ definition, definition_digest, flags (e.g. EMBEDDED_URL), diff

POST /api/v1/tools
{"upstream_server_id": "...", "upstream_name": "invoice_read",
 "public_name": "billing.invoice_read", "risk_class": "standard", "reason": "..."}

POST /api/v1/tools/{tool_id}/versions
{"proposal_id": "...", "definition_digest": "<from the proposal>",
 "authorization": {"operation": "invoice.read", "permission_code": "tool.invoke",
                   "resource_type": "invoice", "resource_id_pointer": "/invoice_id"},
 "reason": "Map reads to invoice IDs"}

POST /api/v1/tools/{tool_id}/versions/{version_id}/approve     (a different person for high risk)
{"definition_digest": "<same digest>", "reason": "Reviewed diff and flags"}

POST /api/v1/tools/{tool_id}/versions/{version_id}/activate
{"reason": "Release"}

POST /api/v1/agents/{agent_id}/grants
{"permission_code": "tool.invoke", "resource_type": "invoice", "effect": "allow",
 "resource_ids": ["inv-1"], "reason": "Billing bot"}

POST /api/v1/tools/{tool_id}/dry-run
{"agent_id": "...", "arguments": {"invoice_id": "inv-1"}}
→ {"allowed": true, "would_dispatch": true, "resource_id": "inv-1", ...}
```

To roll back, activate the previous (deprecated) version. This works only
while the upstream still serves the definition that version pins.

## When the upstream changes a tool

A scheduled or on-demand discovery that sees a different definition records a
new proposal flagged `DEFINITION_DRIFT`. If an active version was affected,
that version is **quarantined**: calls stop at once, and the tool disappears
from `tools/list`. To restore service:

1. Review the new proposal's diff and flags.
2. Propose a version from it, then have it approved and activated.

If the change is unacceptable, reject the proposal and keep the tool
disabled. The quarantined version can only be revoked.
