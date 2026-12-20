# Migration notes

Alembic is the only schema-change mechanism. Applied revisions are never
rewritten; every change is a new revision. Migrations run as their own step,
with the migration-owner role, before a release starts:
- Docker Compose runs them in the one-shot `migrate` service;
- the Helm chart runs them in a pre-install and pre-upgrade Job;
- anywhere else, run `alembic upgrade head` yourself.

| Revision | Milestone | Summary |
|---|---|---|
| `0001_core_tenants` … `0006_audit` | 2 | Phase 1 schema, tenant constraints, append-only audit |
| `0007_credential_rotation` | 3 | Bounded credential overlap (`revokes_at`) |
| `0008_invocation_outcomes` | 6 | Invocation outcome states, explicit active tool versions |
| `0009_tool_governance` | 7 | Tool proposals, version lifecycle with state-machine trigger, upstream revocation, revisions |
| `0010_upstream_credentials` | 8 | Upstream credential bindings (references only), immutable except revocation |

## 0008_invocation_outcomes (Milestone 6)

What it changes:

1. `audit_events.outcome` gains the value `unknown` (constraint
   `ck_audit_events_outcome` is recreated). Audit rows remain append-only.
2. The partial index `ix_audit_tool_dispatch_time` is added on
   `audit_events(occurred_at) WHERE event_type = 'tool.dispatch'`, for the
   reconciler.
3. The unique constraint `uq_tool_versions_id_tool_org (id, tool_id,
   organization_id)` is added.
4. The column `tools.active_version_id` is added, with the composite foreign
   key `fk_tools_active_version` to `tool_versions(id, tool_id,
   organization_id)`.
5. **Backfill.** The highest-numbered version of each tool becomes its active
   version. A tool with no version gets a version 1 snapshot of its current
   `input_schema`, `output_schema` and `configuration`, then becomes active.
6. `ck_tools_active_requires_version`: an `active` tool must have an active
   version.

Behaviour changes to check after upgrading:

- **Version selection.** Execution and discovery now use only the active
  version's schemas and configuration. A pre-0008 version whose configuration
  lacks an `authorization` block **no longer falls back** to the tool row: such
  tools are denied (fail closed). Create a new version with the mapping and
  activate it.
- **New tools.** Creating an active tool now takes three steps: insert the
  tool with `status = 'disabled'`, insert version 1, then set
  `active_version_id` and `status = 'active'`.
- **Rollback.** Re-point the active version with
  `app.services.tool_versions.activate_tool_version`, which audits the change.

Downgrade:

- `alembic downgrade 0007_credential_rotation` drops the active-version column
  and its constraints, and the dispatch index.
- Backfilled version rows are kept, because versions are immutable.
- If any `unknown` audit rows exist, the wider outcome constraint is kept. Audit
  rows cannot be rewritten.

Tested by:
- the upgrade → downgrade → upgrade cycle on PostgreSQL 17, also run in CI;
- `test_migration_0008_backfills_active_versions`;
- `test_database_enforces_one_valid_active_version`.

## Configuration changes in Milestone 6

- `UPSTREAM_ALLOWED_HOSTS` is replaced by `UPSTREAM_ALLOWED_DESTINATIONS`
  (exact origins). The old variable now stops startup with an explanatory
  error.
- Production additionally requires `UPSTREAM_EGRESS_PROXY_URL` and
  `MCP_CURSOR_SECRET`, and refuses `UPSTREAM_ALLOW_PRIVATE_NETWORKS`.
- Compose now runs `api` on an internal-only network behind the Squid egress
  proxy. Rebuild with `docker compose up --build -d`. The existing
  `postgres_data` volume is kept.

## 0009_tool_governance (Milestone 7)

What it changes:

1. **New table `tool_proposals`.** Stores untrusted discovered definitions
   pinned by `definition_digest` (SHA-256). It has review status
   (`pending`/`accepted`/`rejected`), `flags`, and a `previous_proposal_id`
   link. It is unique per `(organization, upstream, upstream_name, digest)`.
2. **New columns on `tool_versions`:**
   - `state` (`proposed`, `approved`, `active`, `deprecated`, `quarantined`,
     `revoked`);
   - `description` and `annotations`;
   - `definition_digest` and `proposal_id`;
   - approval metadata;
   - `state_changed_at` and `state_reason`.

   The partial unique index `uq_tool_versions_one_active` allows at most one
   active version per tool.
3. **Trigger.** `trg_tool_versions_immutable` from 0004 is replaced by
   `trg_tool_versions_guard`. Definitions and configuration stay immutable,
   deletion is still refused, and state changes must follow the lifecycle.
4. **Backfill.** A tool's current active version (with the tool `active`)
   becomes `active`; every other version becomes `approved`
   (`state_reason = 'BACKFILLED_0009'`). These versions have no digest.
5. **Upstreams and tools.** `upstream_servers.status` gains `revoked`, plus
   `revoked_at`. `upstream_servers` and `tools` gain `revision`, used for
   ETags.

Behaviour changes to check after upgrading:

- **Only state `active` executes.** A version inserted directly into the
  database now defaults to `proposed` and does not run. Onboard through the
  control-plane API instead (see `docs/control-plane.md`).
- **Backfilled versions have no digest.** They are not drift-checked. Once an
  upstream has been discovered, they can no longer be re-activated
  (`DEFINITION_UNPINNED`). Propose pinned versions from fresh proposals.
- **Code that wrote `tool_versions` directly must set `state`.**
  `app.services.tool_versions.activate_tool_version` now delegates to the
  governance lifecycle.

Downgrade to `0008_invocation_outcomes`:
- drops the table, the columns and the guard trigger, and restores the 0004
  immutability trigger;
- turns `revoked` upstreams into `disabled`.

Tested by:
- the upgrade → downgrade → upgrade cycle on PostgreSQL 17;
- `test_database_enforces_the_version_state_machine`.

## 0010_upstream_credentials (Milestone 8)

What it changes:
- **New table `upstream_credentials`.** It holds the `kind`
  (`bearer`/`header`/`oauth2_client_credentials`), the `secret_ref`, the
  OAuth client settings, the bound `destination`, the `status`
  (`active`/`revoked`), `rotated_from_id`, the creator, and revocation
  fields.
- **One active binding per upstream** (`uq_upstream_credentials_one_active`).
- **Trigger `trg_upstream_credentials_guard`.** Bindings cannot be deleted,
  every field except the revocation fields is immutable, and a revoked
  binding cannot be reactivated.

There is no data backfill. Values in the legacy
`upstream_servers.credential_secret_ref` column are still ignored, and those
upstreams still fail closed; bind credentials through the API instead.

Downgrade to `0009_tool_governance` drops the table and the trigger.

## 0011_local_admin_login (release 1.1)

What it changes:
- **New table `admin_local_credentials`**: one scrypt password hash per
  built-in administrator, with the temporary-password deadline and lockout
  state.
- **New table `admin_sessions`**: the SHA-256 digest and expiry of each
  built-in session token.

There is no data backfill, and both tables stay empty with `ADMIN_LOGIN=oidc`.

Downgrade to `0010_upstream_credentials` drops both tables. Built-in
administrators then can't sign in, but their memberships are kept.

## 0012_license_state (release 1.3)

What it changes (ADR 0017):
- **New table `license_state`**: exactly one row, with the license key and the
  start of the trial.
- **New column `agents.license_priority_at`**: which agents an owner chose to
  keep running above the limit.

If any agent is active, the trial starts at the time of the migration. Otherwise
it starts when the first agent is activated.

Downgrade to `0011_local_admin_login` drops both, including the stored license
key. Keep the email with your key.
