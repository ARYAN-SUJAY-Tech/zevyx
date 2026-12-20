# Operator runbook: MCP data plane (Milestone 6)

For operators who deploy and support the gateway's `/mcp` endpoint.
Background: ADR 0006–0009, `docs/configuration.md`, `docs/migrations.md`.

## 1. Deploy or upgrade

1. Set the configuration. Production requires:
   - `MCP_ALLOWED_HOSTS` and `MCP_ALLOWED_ORIGINS`;
   - `UPSTREAM_ALLOWED_DESTINATIONS`;
   - `UPSTREAM_EGRESS_PROXY_URL`;
   - `MCP_CURSOR_SECRET` (≥ 32 random characters, the same on every replica).
2. Render the egress proxy rules from the **same**
   `UPSTREAM_ALLOWED_DESTINATIONS` value:
   `python -m app.cli.render_egress_config --output destinations.conf`.
   Compose does this automatically through the `egress-config` service.
3. Apply migrations as the migration-owner role. Compose (the `migrate`
   service) and Helm (a pre-upgrade Job) do this automatically; otherwise run
   `alembic upgrade head`. Then check that `alembic current` shows the latest
   revision with `(head)`.
4. Start the application. Startup fails on invalid or unsafe egress settings;
   read the error rather than relaxing settings.
5. Verify egress enforcement from inside the gateway container:

   ```bash
   docker compose exec -T api python - < deploy/egress/verify_egress.py
   ```

   Every line must read `PASS`. In particular, direct egress must be
   "Network is unreachable".

## 2. Approving an upstream destination

1. Add the exact origin to `UPSTREAM_ALLOWED_DESTINATIONS`, for example
   `https://mcp.vendor.example` (port 443 is implied). A non-443 port is a
   documented exception: list it explicitly and record why.
2. Run `docker compose up -d` (or `helm upgrade`). It renders the proxy rules
   and restarts the proxy and the gateway.
3. Re-run `verify_egress.py`. The new destination must show `proxy allows`,
   and the same host on port 22 must show `proxy refuses`.

## 3. Reading invocation outcomes

Every tool result, success or error, carries
`_meta["io.asg/correlationId"]`. Look up all events for one call:

```sql
SELECT occurred_at, event_type, outcome, reason_code, metadata
FROM audit_events WHERE correlation_id = '<id>' ORDER BY occurred_at;
```

| Final `tool.execution` outcome | Meaning | Action |
|---|---|---|
| `success` | The upstream completed. `RESULT_WITHHELD_OUTPUT_SCHEMA` means it completed but the result broke the approved output schema and was not returned. | For a withheld result, review the tool version or the upstream. |
| `failure` + `execution_state=not_dispatched` | The upstream was never called. Reasons include invalid arguments, destination refused, secret provider unavailable, concurrency exhausted. | Fix the configuration or the client. Safe to retry. |
| `failure` (dispatched) | Non-execution or an upstream error is established: connection refused, JSON-RPC error, `isError` result, `input_required`. | Usually safe to retry after review. |
| `unknown` | The upstream **may** have acted: timeout, disconnect, cancellation, oversized or malformed response, or the gateway could not record the outcome. | **Do not retry automatically.** Check with the upstream owner whether the operation took effect. |

Only an authorization record (`authorization.decision` / `denied`) means the
call was denied. Unknown tools and denied calls look identical to agents by
design; the `reason_code` tells administrators which it was:

| Reason | Meaning |
|---|---|
| `TOOL_QUARANTINED` | The tool changed upstream. Review the new proposal. |
| `TOOL_DISABLED`, `UPSTREAM_DISABLED` | An administrator turned the tool or its server off. |
| `TOOL_NOT_ACTIVATED` | The tool has no active version. |
| `TOOL_UNKNOWN` | No tool has the requested name. Repeated attempts can mean a misconfigured or probing agent. |
| Anything else | The agent's grants or policies don't allow the call. |

The name the agent asked for is in `metadata.requested_tool`. It is `null` if
the name was malformed or looked like a credential.

## 4. Alerts

These log events are emitted at CRITICAL or WARNING level, in structured JSON
with the field `event`:

| Event | Meaning | Response |
|---|---|---|
| `asg.alert.authorization_audit_failed` | Writing the authorization audit failed, so nothing executed (I-5). | Check database health and permissions on `audit_events`. |
| `asg.alert.dispatch_write_failed` | The dispatch record could not be written, so the upstream was not called. | Check database health. |
| `asg.alert.outcome_write_failed` | The upstream may have completed, but the outcome was not stored. The agent was told the outcome is unknown. | Check database health. The reconciler will append `unknown`; confirm with the upstream owner. |
| `asg.alert.stale_dispatch` | The reconciler marked dispatches `unknown`. | Investigate crashes or restarts around `occurred_at`. |

## 5. Reconciler

The reconciler runs inside each gateway process every
`INVOCATION_RECONCILE_INTERVAL_SECONDS`. A PostgreSQL advisory lock prevents
duplicate writes across replicas. To run it on demand, for example after an
outage:

```bash
PYTHONPATH=backend python -c "import asyncio; \
from app.core.config import get_settings; \
from app.database.session import create_database_resources; \
from app.mcp_gateway.reconciler import reconcile_stale_dispatches; \
s=get_settings(); e,f=create_database_resources(s); \
print(asyncio.run(reconcile_stale_dispatches(f, stale_after_seconds=s.invocation_stale_after_seconds)))"
```

## 6. Onboarding, rollback and drift (Milestone 7)

Onboarding is API-only; the full route table and a walkthrough are in
`docs/control-plane.md`. The order is:
1. register and enable the upstream;
2. discover its tools;
3. review the proposal's flags and diff;
4. create the tool;
5. propose a version (quote the digest);
6. have it approved (quote the digest), by a different person for
   high-risk tools;
7. activate it;
8. grant access.

**Rollback.** Activate the previous, `deprecated` version, with a reason. It
is audited as `tool.version.activated` / `TOOL_VERSION_ROLLBACK`. Rollback is
refused with `DEFINITION_DRIFTED` if the upstream no longer serves that
version's pinned definition.

**Quarantine** (`asg.alert.tool_quarantined`). The upstream changed or
removed an approved tool, and the active version stopped executing at once.
1. Look at `GET /api/v1/tool-proposals?status=pending` for the new
   definition, and its `diff`.
2. If the change is expected, propose, approve and activate a new version.
3. If not, reject the proposal, keep the tool disabled, and contact the
   upstream owner. Treat unexplained description changes as possible
   prompt-injection attempts.

**`asg.alert.drift_check_failed`.** The scheduled re-check could not reach an
upstream. Unreachable is not drift, so nothing is quarantined, but drift
cannot be detected either until the upstream answers again.

## 6a. Upstream credentials (Milestone 8)

**Set up Vault.** Use KV v2. Give the gateway a policy that only allows
`read` on `<mount>/data/<SECRET_PATH_PREFIX>/*`. Run Vault Agent or another
token sink that writes to `VAULT_TOKEN_FILE`. Set `SECRET_PROVIDER=vault`.

**Bind a credential.** For each upstream:
1. Write the secret to `<prefix>/<organization_id>/<name>`.
2. Call `PUT /api/v1/upstream-servers/{id}/credential` with `If-Match`, for
   example
   `{"kind": "bearer", "secret_ref": "vault:asg/<org>/<name>#token", "reason": …}`.
   The secret is checked before the binding is saved.

**Rotate.**
- In place: write a new version in Vault. It takes effect within
  `SECRET_CACHE_TTL_SECONDS`.
- Immediately: bind a new reference (`PUT` again). The old binding is revoked
  in the same transaction.

**Revoke.** Call `DELETE …/credential` with a reason. The next call no longer
sends the secret.

**Alerts and states:**
- `asg.alert.upstream_credential_unavailable` means a call was refused before
  dispatch. Its `reason_code` is one of `SECRET_PROVIDER_UNAVAILABLE`,
  `SECRET_NOT_FOUND`, `SECRET_ACCESS_DENIED`, `UPSTREAM_TOKEN_REJECTED`,
  `TOKEN_ENDPOINT_NOT_ALLOWED` or `CREDENTIAL_DESTINATION_MISMATCH`.
- `/health/ready` returning `degraded` with `secret_provider: unavailable`
  means Vault is unreachable. Credentialed calls fail closed; others continue.
- `UPSTREAM_CIRCUIT_OPEN` in execution events means the upstream failed
  repeatedly at the transport level. Calls fail fast and are retried
  automatically after `UPSTREAM_CIRCUIT_RESET_SECONDS`.

**Shutdown.** The container drains in-flight calls for up to 30 s on SIGTERM.
Give orchestrators a grace period of at least 40 s.

## 6b. Team, audit export and the evaluation Vault

- **Team.** Manage administrators with `/api/v1/memberships`. Only owners
  grant owner or admin. The last active owner cannot be removed or demoted.
  Disabling someone takes effect on their next request.
- **Built-in accounts** (`ADMIN_LOGIN=local`). In a gateway container:
  - forgotten or locked password:
    `python -m app.cli.local_admin reset-password --email <email>`. This also
    ends that person's sessions;
  - a person who already has an account in another organization:
    `... add-member --organization-slug <slug> --email <email> --role <role>`.
  - Watch the audit trail for `admin.login_locked`.
- **SIEM ingestion.** Poll
  `GET /api/v1/audit-events/export?since=<last checkpoint>&until=<now>`
  (NDJSON, oldest first, window of 31 days or less, at most 200,000 rows). Add
  `format=csv` for a table people can read.
  A final `{"truncated": true}` line means the window was too large: narrow
  it. Use an `auditor` account for the collector.
- **Evaluation Vault** (`compose.vault.yaml`). `vault-init` unseals Vault and
  issues a fresh read-only gateway token on every `up`. Secrets persist in
  the `vault_data` volume. The unseal key and root token live in the
  `vault_keys` volume, which is convenient but not production-grade; for
  production use your own Vault with auto-unseal. Use
  `deploy/vault/put-secret.sh` to store secrets and
  `deploy/vault/root-token.sh` to sign in to the UI. If your stack uses a
  non-default Compose project name, set `COMPOSE_PROJECT_NAME` first.

## 7. Known limitations (Milestone 6)

- Vault KV v2 is the only production secret provider; cloud secret managers
  are future adapters. Secret and token caches, and circuit-breaker state, are
  per process.
- Each call opens its own connection (no pooling), which favours isolation
  over throughput until M10.
- Administrator accounts and memberships are still provisioned out-of-band
  (`app.cli.bootstrap_organization`); there is no membership API yet.
- Versions created before 0009 have no definition digest. They are not
  drift-checked, and they cannot be re-activated once the upstream has been
  discovered.
- Review flags are heuristics, and drift detection runs on a schedule (default
  hourly): an upstream can change between checks. Pinning prevents a changed
  definition from being *approved*, but it cannot stop an upstream from
  behaving differently for the same definition.
- In-process limits only: concurrency slots are per process. Distributed
  limits, rate limits and quotas arrive in M10.
- Upstream `input_required` (multi-round-trip) and Tasks results are refused.
  Idempotency keys are not supported, and calls are never retried.
- Resource authorization supports one top-level string resource ID per call.
  Collections, ownership resolvers and namespace-scoped calls arrive in M9.
- Recursive JSON schemas are refused. Regex backtracking is bounded only by
  pattern length and by validating off the event loop.
- `tools/list` cursors are signed but not time-limited. They contain only the
  last returned public tool name.
- The local Compose egress proxy blocks private ranges, so in-Compose mock
  upstreams need a reviewed development exception (M7A).
- Audit rows have no tamper evidence beyond database triggers and role
  separation (M10).
- The dependency lock pins versions but not hashes.
