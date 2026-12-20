# ZEVYX --- Security Model

**Document:** `security-model.md`\
**Version:** 1.0\
**Status:** Phase 1 security baseline\
**Last updated:** 10 November 2026

------------------------------------------------------------------------

## 1. Purpose

This document defines the security model for ZEVYX (called ASG in
this document): how agents are identified and authenticated, how
permissions are granted and evaluated, how requests are authorized, how
credentials are protected, and how security decisions are audited.

The gateway is a **policy enforcement point** between AI agents and
protected tools. It must not rely on an agent's self-declared identity,
role, intent, or claims about its permissions.

### 1.1 Security objectives

1.  Only registered, active agents can authenticate.
2.  Each request is associated with a verified agent and organization.
3.  Agents receive least-privilege access to explicitly scoped
    resources.
4.  Every tool invocation is independently authorized.
5.  No agent can grant itself additional permissions.
6.  Cross-tenant access is denied by default.
7.  Revocation and credential rotation are supported.
8.  Security decisions are explainable and auditable.
9.  Authorization and policy failures do not result in tool execution.
10. Security controls remain independent of the agent framework and LLM.

### 1.2 Non-goals for Phase 1

Phase 1 does not attempt to prove that an agent's reasoning is safe,
eliminate prompt injection, or guarantee that an authorized action is
benign. Those concerns require additional controls in later phases.
Authentication and authorization establish **who may perform which
operation on which resource**, not whether the agent's entire task is
harmless.

------------------------------------------------------------------------

## 2. Security actors and trust boundaries

### 2.1 Actors

  -----------------------------------------------------------------------
  Actor                   Description             Trust level
  ----------------------- ----------------------- -----------------------
  Organization            Manages organization,   Trusted only after
  administrator           agents, tools, and      admin authentication
                          grants                  and authorization

  AI agent                Requests tools through  Untrusted caller
                          the gateway             

  AI application / MCP    Hosts agent workflow    Untrusted unless
  host                    and connects through an independently
                          MCP client              authenticated

  Gateway                 Authenticates,          Trusted enforcement
                          authorizes, enforces    boundary
                          policy, and mediates    
                          execution               

  Upstream MCP server     Exposes tools to the    Explicitly configured
                          gateway                 external dependency

  Tool / data resource    Database, API,          Protected resource
                          repository, file        
                          service, or other       
                          protected system        

  Auditor / operator      Reviews logs and        Read-only or narrowly
                          operational state       privileged access
  -----------------------------------------------------------------------

### 2.2 Trust boundaries

1.  **Client → Gateway:** Treat messages, arguments, tool names, and
    client-provided identity fields as untrusted.
2.  **Gateway → Database:** Use least-privilege database credentials and
    tenant-scoped access.
3.  **Gateway → Upstream:** Connect only to administrator-approved
    upstreams; protect upstream credentials.
4.  **Administrator → Control plane:** Require authentication, role
    checks, and audit for all sensitive changes.
5.  **Tenant → Tenant:** Enforce isolation at application and, where
    practical, database layers.
6.  **Tool output → Agent:** Treat returned content as untrusted data.
    It may contain malicious instructions or sensitive data.

------------------------------------------------------------------------

## 3. Agent identity model

### 3.1 Stable identity

Each registered agent receives a gateway-generated immutable identifier,
preferably a UUID. An agent's display name is not its identity and need
not be globally unique.

An agent identity is bound to:

-   `agent_id`: immutable unique identifier.
-   `organization_id`: owning tenant.
-   `status`: pending, active, disabled, or revoked.
-   `owner_id`: responsible administrator or service identity.
-   `created_at` and `updated_at`.
-   Optional descriptive metadata, including framework and runtime.

The gateway must resolve the authenticated principal from verified
credentials and trusted records. A request body such as
`{"agent_id": "agent_001"}` does not authenticate the caller.

### 3.2 Agent identity versus human identity

An agent identity is a workload/service identity, not a human user's
login. The gateway should distinguish:

-   **Agent principal:** the registered workload making the tool
    request.
-   **Human administrator:** a person authorized to manage the gateway.
-   **Initiating user (future capability):** an end user on whose behalf
    an agent acts.

Phase 1 authorizes the agent principal. If user-delegated access is
introduced later, the gateway must preserve both the agent identity and
the initiating user's identity and define how user permissions constrain
agent permissions. Do not imply user-level authorization exists when it
has not been implemented.

### 3.3 Identity lifecycle

Allowed states:

  State                    Can authenticate? Meaning
  ------------ ----------------------------- ---------------------------------------
  `pending`                               No Registered but not approved/activated
  `active`       Yes, subject to permissions Operational
  `disabled`                              No Temporarily suspended
  `revoked`                               No Access withdrawn

Transitions must be authenticated administrative actions and audited.
Re-enabling a revoked identity should require an explicit controlled
process; the safer default is to create a new identity and credentials.

------------------------------------------------------------------------

## 4. Authentication model

### 4.1 Phase 1 recommendation

Use standards-based machine-to-machine authentication rather than a
custom authentication protocol.

Recommended approach:

-   OAuth 2.0-compatible access tokens for remote service
    authentication.
-   Short-lived, signed access tokens.
-   A trusted issuer and key-management process.
-   TLS for all network connections.
-   Strict issuer, audience, expiry, and signature validation.
-   Server-side agent status and revocation checks.

The exact OAuth grant, token format, provisioning workflow, and MCP
authorization profile must be selected in the MCP integration
specification based on the supported deployment model and current
protocol requirements. Do not assume every MCP client or deployment uses
the same authentication flow.

### 4.2 Token validation requirements

For every authenticated request, validate as applicable:

1.  Signature against trusted issuer keys.
2.  Allowed signing algorithm; reject `none` and unexpected algorithms.
3.  Issuer (`iss`) matches configured trusted issuer.
4.  Audience (`aud`) identifies this gateway/resource server.
5.  Expiry (`exp`) has not passed.
6.  Not-before (`nbf`) is satisfied, if present.
7.  Subject (`sub`) maps to the expected agent identity.
8.  Token type and intended use are appropriate.
9.  Required scopes or client claims are present, but do not treat them
    as the sole authorization source.
10. The agent is still active in the gateway registry.

Do not accept tokens intended for another API or upstream service. Do
not forward an agent's gateway access token to an upstream MCP server.

### 4.3 Authentication is not authorization

A valid token proves that a caller is an authenticated principal. It
does not prove that the principal may use a particular tool or access a
particular resource.

The gateway must perform authorization for every protected operation
even after authentication succeeds.

### 4.4 Credential provisioning

Credential provisioning is an administrative control-plane operation.

Minimum requirements:

-   Only authorized administrators or a trusted provisioning process can
    register agents and issue credentials.
-   Initial secrets are shown or delivered only through a secure
    provisioning channel.
-   Store only a secure hash for opaque secrets, or a secure
    reference/public-key metadata for asymmetric credentials.
-   Never store reusable secrets in plaintext.
-   Never place credentials in URLs, logs, analytics events, or error
    messages.
-   Support rotation and revocation.
-   Use separate credentials per agent; do not share one credential
    across unrelated agents.

For signed tokens, the gateway generally validates with trusted public
keys. Private signing keys remain with the trusted issuer and must be
protected by an appropriate key-management system.

### 4.5 Credential rotation

A rotation process should:

1.  Create or register the replacement credential.
2.  Allow a controlled overlap period if operationally required.
3.  Update the agent securely.
4.  Confirm successful use of the new credential.
5.  Revoke the old credential.
6.  Record the rotation event.

The overlap must be bounded. Emergency revocation should not wait for a
rotation window.

### 4.6 Revocation and token lifetime

Short-lived access tokens limit exposure but do not replace server-side
revocation.

For Phase 1, each request should check that the agent and credential are
still active. If token revocation is not represented in the token
itself, use a server-side credential status/version check or a carefully
invalidated cache. A cache must not allow revoked access to persist
beyond the documented revocation window.

Define and test a maximum revocation propagation time. For sensitive
operations, prefer a live authoritative status check.

### 4.7 Authentication failure behaviour

Reject requests with a generic external error and a safe internal reason
code. Do not reveal whether a particular agent ID, credential, or
organization exists to unauthenticated callers. Record security-relevant
failures without recording submitted secrets.

------------------------------------------------------------------------

## 5. Authorization model

### 5.1 Model overview

Phase 1 uses **RBAC with resource-scoped grants**, with an extension
path to ABAC.

-   RBAC makes common administration manageable through roles.
-   Resource scopes constrain where a permission applies.
-   Direct agent grants can handle exceptional cases, but must be
    explicit and audited.
-   ABAC can add contextual conditions in a later phase.

Conceptual model:

``` text
Organization
   |
   +--- Agent
          |
          +--- Role assignments
          |       |
          |       +--- Permissions
          |
          +--- Explicit direct grants
                         |
                  Resource scopes
                         |
                  Policy evaluation
                         |
                   Allow / Deny
```

### 5.2 Permission tuple

A permission should express at least:

  Dimension   Meaning                         Example
  ----------- ------------------------------- ----------------------------
  Subject     Agent or role receiving grant   `finance-agent`
  Action      Operation allowed               `read`
  Resource    Tool or resource class          `database.finance_records`
  Scope       Subset of resource              `department:finance`
  Effect      Allow or deny                   `allow`
  Tenant      Organization boundary           `org_001`

Illustrative grant:

``` json
{
  "organization_id": "org_001",
  "subject": {
    "type": "agent",
    "id": "agent_001"
  },
  "resource": "database.finance_records",
  "actions": ["read"],
  "scope": {
    "department": "finance"
  },
  "effect": "allow"
}
```

This is a conceptual example, not a frozen API schema.

### 5.3 Role design

Roles are organization-scoped permission bundles. Example roles may
include `hr_reader`, `finance_analyst`, or `devops_operator`, but the
product must not hardcode a fixed role catalog.

Administrators should be able to create roles and assign permissions
subject to their own administrative authority. Avoid a design where any
agent can assign roles or modify grants.

### 5.4 Direct grants

Direct agent permissions may be useful for one-off exceptions. They
must:

-   Be explicitly created by an authorized administrator.
-   Be scoped to an organization, resource, action, and optional expiry.
-   Be auditable.
-   Not silently bypass explicit deny policies.
-   Be visible in the agent's effective-permission view.

### 5.5 Resource scope enforcement

A permission to call `database.read` is not permission to read every
database, table, row, or tenant.

The authorization engine must evaluate the actual resource requested.
Resource identifiers and scope attributes must be derived or validated
against trusted server-side information. Do not trust an agent-supplied
department, tenant, or ownership field without verifying it.

For database tools, avoid passing arbitrary SQL directly to an
unrestricted database account. Prefer constrained operations,
parameterized queries, approved views, or a dedicated tool
implementation that enforces row/table scope.

### 5.6 Permission administration

-   Only authorized administrators may create or modify roles and
    grants.
-   Agents cannot modify their own permissions.
-   Permission changes are audited with actor, before/after values,
    timestamp, and reason.
-   The effective permission set must be inspectable by administrators.
-   Changes must take effect within a defined propagation window.

------------------------------------------------------------------------

## 6. Authorization decision procedure

Every tool invocation must follow a consistent decision procedure.

### 6.1 Inputs

-   Authenticated principal.
-   Organization/tenant context.
-   Agent status.
-   Requested tool and operation.
-   Validated tool arguments.
-   Target resource and scope.
-   Effective role and direct grants.
-   Applicable policies.
-   Relevant environment/context attributes.

### 6.2 Evaluation sequence

1.  Confirm authentication succeeded.
2.  Confirm agent is active and belongs to the resolved organization.
3.  Resolve the tool from the trusted registry and confirm it is
    available to the tenant.
4.  Validate the tool name, operation, and arguments against the
    registered schema.
5.  Derive the target resource and scope from validated arguments and
    trusted metadata.
6.  Load the agent's current role assignments and direct grants.
7.  Evaluate whether an applicable allow exists.
8.  Evaluate explicit deny rules and mandatory organization/platform
    policies.
9.  Apply deny-overrides semantics.
10. Return a structured decision with a stable reason code.
11. If allowed, pass the approved request to the execution engine.
12. Record the decision and execution outcome.

### 6.3 Decision precedence

For Phase 1, use these rules:

1.  **Default deny:** no matching allow means deny.
2.  **Explicit deny wins:** a matching deny overrides a matching allow.
3.  **Tenant boundary is mandatory:** cross-tenant access is denied
    regardless of role.
4.  **Resource scope is mandatory:** a broad action permission cannot
    override an out-of-scope resource.
5.  **Policy constraints apply:** organization/platform restrictions may
    narrow access.
6.  **Ambiguity means deny:** if the gateway cannot reliably identify
    the resource or evaluate the rule, deny.

Avoid complex wildcard precedence in Phase 1. Keep resource matching
explicit and deterministic. Define canonical resource identifiers and
normalization rules in the database and API specifications.

### 6.4 Decision response

Internal decision object (illustrative):

``` json
{
  "decision": "deny",
  "reason_code": "RESOURCE_SCOPE_MISMATCH",
  "agent_id": "agent_001",
  "tool_id": "database.read",
  "policy_version": "v1"
}
```

Do not expose sensitive internal policy details to an untrusted agent.
Return a safe protocol error while retaining the detailed reason in
protected audit records.

------------------------------------------------------------------------

## 7. Administrative authorization

The gateway control plane is security-sensitive. It must have a separate
administrative authorization model from agent tool permissions.

At minimum, distinguish:

-   **Organization Owner:** manages organization administrators and
    critical tenant settings.
-   **Organization Administrator:** manages agents, tools, roles,
    grants, and policies within their organization.
-   **Auditor / Read-only Operator:** views permitted audit and
    configuration data but cannot change access.
-   **Platform Operator:** performs narrowly scoped platform operations
    across tenants, with strong audit and operational controls.

These are proposed roles, not a requirement to build a full enterprise
IAM system in Phase 1. The first implementation may use a small set of
administrator roles, but it must not expose unauthenticated registration
or permission-management endpoints.

Administrative actions requiring audit include:

-   Organization creation or suspension.
-   Agent registration, disablement, revocation, or reactivation.
-   Credential issuance, rotation, and revocation.
-   Tool/upstream registration or configuration changes.
-   Role and permission changes.
-   Policy creation, update, activation, or rollback.
-   Audit export and access to sensitive security records.

------------------------------------------------------------------------

## 8. Tenant isolation

Tenant context must be derived from the authenticated identity and
verified against server-side records.

Requirements:

-   Every tenant-owned record includes an organization identifier.
-   Every repository query is scoped to the resolved organization.
-   A caller cannot select another tenant by changing a request
    parameter.
-   Agent, tool, role, policy, and audit references must be checked for
    tenant consistency.
-   Cache keys include tenant identity.
-   Background jobs preserve and validate tenant context.
-   Cross-tenant negative tests are mandatory.
-   PostgreSQL row-level security may be added as defence in depth, not
    as a substitute for correct application authorization.

No implicit cross-tenant sharing is permitted. Any future shared
resource feature must be explicit, reviewed, and auditable.

------------------------------------------------------------------------

## 9. MCP-specific security requirements

The MCP-facing gateway must apply both protocol-level security and
application-level authorization.

1.  Follow the current MCP authorization specification for the selected
    transport and deployment model.
2.  Validate the access token's audience for the gateway; do not accept
    tokens intended for another resource.
3.  Do not blindly forward inbound bearer tokens to upstream MCP
    servers.
4.  Authenticate upstream connections separately and use credentials
    scoped to the upstream resource.
5.  Only connect to administrator-approved upstream server
    configurations.
6.  Do not accept arbitrary upstream URLs or transport commands from
    agents.
7.  Apply tool-level authorization on every invocation, even when tool
    discovery filtered the list.
8.  Validate tool arguments against the gateway's registered schema.
9.  Enforce request-size, timeout, concurrency, and connection limits.
10. Validate upstream responses and avoid leaking upstream secrets or
    internal error details.

MCP transport authentication does not replace the gateway's own
per-agent, per-tool, and per-resource authorization.

------------------------------------------------------------------------

## 10. Audit and security event requirements

### 10.1 Events to record

-   Authentication success and failure.
-   Agent state and credential changes.
-   Authorization allow and deny decisions.
-   Tool invocation start and completion.
-   Upstream errors and timeouts.
-   Tool registry and upstream configuration changes.
-   Role, permission, and policy changes.
-   Administrative access to sensitive audit data.

### 10.2 Minimum event fields

-   Event ID and UTC timestamp.
-   Organization ID.
-   Agent ID, where authenticated.
-   Actor type and actor ID.
-   Correlation/request ID.
-   Tool and operation.
-   Safe resource reference or classification.
-   Decision and reason code.
-   Policy/version reference.
-   Execution outcome and duration.
-   Source metadata needed for investigation, subject to privacy policy.

### 10.3 Data minimization

Never log access tokens, passwords, private keys, client secrets, or
unrestricted raw tool payloads. Sensitive arguments should be omitted,
redacted, or represented by safe metadata. Define retention, access
control, and export rules separately.

Audit records should be append-only for ordinary application roles.
Protect audit integrity through restricted database permissions and, in
a later production-hardening phase, tamper-evident storage or external
immutable retention.

------------------------------------------------------------------------

## 11. Failure and abuse handling

  -----------------------------------------------------------------------
  Condition                           Required security behaviour
  ----------------------------------- -----------------------------------
  Missing/invalid token               Reject authentication

  Expired token                       Reject authentication

  Wrong issuer or audience            Reject authentication

  Agent disabled/revoked              Reject authentication

  Registry/status check unavailable   Do not execute protected operation

  Authorization error                 Deny

  Policy evaluation error             Deny

  Missing or ambiguous resource scope Deny

  Tool not registered/approved        Reject

  Invalid arguments                   Reject before upstream call

  Unapproved upstream                 Do not connect

  Audit persistence unavailable       Fail closed for protected
                                      operations in Phase 1

  Rate/size/concurrency limit         Reject or throttle
  exceeded                            

  Upstream timeout                    Controlled failure; record outcome
                                      if possible
  -----------------------------------------------------------------------

Return safe, non-revealing errors to clients. Preserve detailed reason
codes internally. Avoid account enumeration through authentication error
differences.

------------------------------------------------------------------------

## 12. Security testing requirements

Automate tests for at least the following:

### Authentication

-   Valid token is accepted for the correct audience.
-   Expired token is rejected.
-   Invalid signature is rejected.
-   Wrong issuer or audience is rejected.
-   Token with unsupported algorithm is rejected.
-   Disabled and revoked agents are rejected.
-   Revoked credential cannot be reused.
-   A request-body `agent_id` cannot impersonate another agent.

### Authorization

-   Agent can perform an explicitly allowed action.
-   Agent cannot perform an ungranted action.
-   Explicit deny overrides allow.
-   Resource-scope mismatch is denied.
-   A broad tool permission does not grant access to all resources.
-   Agent cannot grant itself permissions.
-   Permission revocation takes effect within the defined window.
-   Unknown tools and operations are denied.

### Tenant isolation

-   Agent from Tenant A cannot read Tenant B records.
-   Tenant A cannot reference Tenant B's tool or policy IDs.
-   Changing tenant identifiers in request payloads does not change
    resolved tenant context.
-   Cache and background-job contexts cannot cross tenant boundaries.

### MCP and execution

-   Hidden tool invocation is denied.
-   Malformed tool arguments never reach upstream.
-   Unapproved upstream endpoints are rejected.
-   Inbound gateway tokens are not forwarded upstream.
-   Denied calls do not cause upstream side effects.
-   Upstream timeout and failure are handled safely.

### Audit

-   Allow and deny decisions create correlated events.
-   Administrative changes are recorded.
-   Secrets and raw credentials do not appear in logs.
-   Audit write failure prevents protected execution under the Phase 1
    fail-closed rule.

------------------------------------------------------------------------

## 13. Phase 1 implementation decisions

  -----------------------------------------------------------------------
  Area                                Decision
  ----------------------------------- -----------------------------------
  Principal                           Registered agent workload identity

  Identity                            Gateway-generated immutable agent
                                      ID

  Tenant                              Resolved from verified identity and
                                      server-side registry

  Authentication                      Standards-based OAuth
                                      2.0-compatible machine
                                      authentication; exact profile
                                      finalized with MCP design

  Tokens                              Short-lived, signed,
                                      audience-restricted

  Credential storage                  Hash or secure secret/key
                                      reference; no plaintext reusable
                                      secrets

  Authorization                       RBAC plus resource-scoped
                                      permissions

  Direct grants                       Explicit, auditable exceptions

  Default decision                    Deny

  Deny precedence                     Explicit deny overrides allow

  Resource checks                     Required for every tool invocation

  Revocation                          Server-side active-state/credential
                                      check with defined propagation
                                      target

  Upstream credentials                Separate, scoped credentials; no
                                      blind token forwarding

  Tenant isolation                    Enforced in application and tested;
                                      database defence in depth

  Audit                               Correlated, minimized, append-only
                                      for ordinary roles

  Failure mode                        Fail closed for protected
                                      operations
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 14. Open decisions for companion documents

The following must be resolved before implementing the affected
functionality:

1.  **Token profile and provisioning:** issuer, token format,
    grant/client authentication method, signing algorithm, key rotation,
    and revocation strategy.
2.  **MCP auth profile:** exact supported protocol version, Streamable
    HTTP authorization behaviour, and local development/test
    authentication.
3.  **Permission schema:** canonical action names, resource identifiers,
    scope representation, role assignment, and direct-grant precedence.
4.  **Administrative identity:** how administrators authenticate and
    which roles are included in the first release.
5.  **Revocation SLO:** maximum acceptable delay for agent and
    credential revocation.
6.  **Audit policy:** required fields, retention, access control, and
    behaviour when persistence is unavailable.
7.  **Upstream credentials:** supported authentication modes for
    upstream MCP servers and secure secret storage.

These decisions will be specified in `database-schema.md`,
`mcp-integration.md`, and `api-specification.md`. Do not silently invent
different rules in individual modules.

------------------------------------------------------------------------

## 15. Primary references

Use primary documentation and verify the current version during
implementation:

-   MCP specification: https://modelcontextprotocol.io/specification
-   MCP authorization:
    https://modelcontextprotocol.io/specification/draft/basic/authorization
-   OAuth 2.0 Security Best Current Practice (RFC 9700):
    https://www.rfc-editor.org/rfc/rfc9700
-   OAuth 2.0 (RFC 6749): https://www.rfc-editor.org/rfc/rfc6749
-   JWT (RFC 7519): https://www.rfc-editor.org/rfc/rfc7519
-   JWT Best Current Practices (RFC 8725):
    https://www.rfc-editor.org/rfc/rfc8725
-   OWASP API Security Top 10: https://owasp.org/API-Security/

------------------------------------------------------------------------

**Status:** Phase 1 security baseline. This document defines the
security invariants that implementation modules must preserve.
Protocol-specific and persistence-specific details are finalized in the
companion specifications.

------------------------------------------------------------------------

## Milestone 6 threat-model notes (MCP data plane hardening)

Implemented controls (see `docs/m6-review.md`; ADR 0007, 0008 and 0009):

| Threat | Control | Evidence |
|---|---|---|
| SSRF to internal services or cloud metadata | Exact `(scheme, host, port)` allowlist; address deny list; connections pinned to validated addresses; Squid egress proxy as the only route out of the `api` container. Production requires the proxy. | `test_m6_review_findings.py` (F04, F05, F13); `test_mcp_hardening_units.py`; `deploy/egress/verify_egress.py` |
| DNS rebinding | One resolution per call (gateway in direct mode, proxy in proxy mode); the transport refuses other hosts and ports | `test_f13_connection_uses_the_validated_address_without_re_resolving`, `test_proxy_mode_routes_through_egress_proxy_without_local_dns` |
| Resource exhaustion from upstream responses | Streaming byte limits on decoded bytes; encoded bodies refused; header limit; total deadline; bounded slot wait | `test_f01_*` (oversized, chunked, endless SSE, gzip, slow-drip, huge headers) |
| Resource exhaustion from approved schemas | Expansion, branch, reference and pattern bounds; validation off the event loop | `test_f10_*`, `test_unsafe_schemas_are_rejected` |
| Hidden retries of side-effecting calls | `input_required` is never replayed; no gateway retries | `test_f02_*` |
| Misreported side effects | Dispatch committed before sending; `unknown` outcome; reconciler; outcome-write alert | `test_f07_*`, `test_f08_*`, `test_f09_*`, `test_reconciler_*` |
| Tool enumeration and schema probing | Identical response for unknown and denied tools; validation after authorization; deny-aware discovery | `test_f18_*`, `test_cross_tenant_call_is_indistinguishable_from_unknown_tool` |
| Routing-header confusion | SDK rejects `Mcp-Method`/`Mcp-Name` mismatches (`-32020`); authorization uses the body only | `test_mismatched_routing_headers_are_rejected_before_authorization` |
| Credential leakage upstream | The outbound transport strips `Authorization`, `Cookie` and `Proxy-Authorization`; no upstream credentials until M8 | `test_inbound_style_credentials_are_never_sent_upstream`, interoperability tests |
| Version confusion and rug pull of an active tool | One explicit active version enforced by a foreign key and check constraint; immutable versions; audited rollback | `test_database_enforces_one_valid_active_version`, `test_rollback_*` |
| Vulnerable dependencies and leaked secrets | Locked dependencies, `pip-audit` and gitleaks in CI | `.github/workflows/ci.yml` |

Residual risks and limitations are listed in `docs/operations/runbook.md` §7.
In particular: in-process concurrency only, no upstream secret provider, no
tamper evidence beyond triggers, and regex backtracking bounded only by
pattern length.

------------------------------------------------------------------------

## Milestone 7 threat-model notes (control plane and tool governance)

| Threat | Control | Evidence |
|---|---|---|
| Tool rug pull (upstream changes an approved tool) | Approval bound to a definition digest; activation requires the latest observed digest; drift quarantines the active version immediately | `test_upstream_drift_quarantines_and_never_activates_without_approval`, `test_stale_deprecated_version_cannot_activate_after_drift`, `test_tool_removed_upstream_is_quarantined` |
| Prompt injection in tool descriptions | Proposals are untrusted data with review flags; runtime advertises the pinned, approved description only | `test_proposal_review_shows_flags_and_untrusted_definition`, `test_runtime_uses_pinned_description_not_live_upstream_text` |
| Tool spoofing by name | Collision and look-alike flags (homoglyph skeleton); confusable public names refused | `test_lookalike_public_name_is_refused`, `test_lookalike_names_share_a_skeleton` |
| Privilege escalation through the control plane | Server-enforced role matrix on every route; separation of duties for high-risk approvals | `test_role_matrix_for_every_route`, `test_separation_of_duties_for_high_risk_tools` |
| Cross-tenant governance access | Organization-scoped lookups (404) and membership-checked tenant header (403) on every route | `test_cross_tenant_access_is_denied_for_every_route` |
| Lost updates and racing decisions | ETag/If-Match; conditional state transitions; DB state machine and one-active-version index | `test_optimistic_concurrency_on_upstream_updates`, `test_concurrent_approvals_yield_exactly_one_winner`, `test_database_enforces_the_version_state_machine` |
| Untrusted annotations used for authorization | Annotations are stored and flagged, never read by authorization | `test_annotations_are_flagged_as_untrusted`; authorization code reads only versioned mappings |
| Unreviewable governance changes | Every change audited with actor, reason, before/after digest and changed fields | lifecycle and concurrency tests assert audit contents |

------------------------------------------------------------------------

## Milestone 8 threat-model notes (upstream secrets and connectivity)

| Threat | Control | Evidence |
|---|---|---|
| Upstream secrets leaking to agents, logs, audit or APIs | References only in the database; `SecretStr` values; redacting reprs; reason-code-only errors; no API returns values | `test_credential_is_injected_and_never_leaks` (canary scan of DEBUG logs, DB rows, API responses, tool results; a mutation check proves detection) |
| Cross-tenant secret access | Reference paths must be under `<prefix>/<organization_id>/` (checked at bind and at use) | `test_tenant_scope_is_enforced`, `test_binding_validates_scope_and_resolvability` |
| Credential sent to the wrong host | Binding pinned to the exact destination; endpoint change revokes; per-request destination check in the transport | `test_endpoint_change_revokes_the_binding`, `test_resolver_refuses_unsafe_bindings` |
| Revoked or rotated credential still used | Binding read per call; rotation and revocation invalidate cache; immutable bindings (trigger) | `test_revocation_applies_to_the_next_call`, `test_bindings_are_immutable_in_the_database`, `test_cache_serves_until_invalidated` |
| Secret-store or proxy outage bypassing controls | Fail closed before dispatch; readiness reports degradation | `test_secret_provider_outage_fails_closed_without_dispatch`, `test_egress_proxy_outage_fails_closed_without_reaching_upstream`, `test_vault_unreachable_fails_closed` |
| Token pass-through / confused deputy | OAuth tokens obtained by the gateway for the upstream's `resource`; inbound tokens never forwarded | `test_oauth_client_credentials_flow`, interoperability header assertions |
| Header injection via credential config | Header names validated; hop-by-hop, MCP routing, cookie and forwarding headers refused | `test_forbidden_injection_headers` |
| Upstream flapping exhausting the gateway | Per-upstream circuit breaker, fail fast before dispatch | `test_circuit_breaker_*` |

------------------------------------------------------------------------

## Release 0.8 threat-model notes (team, audit, deployment)

| Threat | Control | Evidence |
|---|---|---|
| Administrator privilege escalation | Only owners grant `owner` or `admin`; admins manage only operators and auditors, including by promotion | `test_invite_escalation_rules`, `test_admin_cannot_modify_owners_or_admins` |
| Lock-out or hostile takeover | The last active owner cannot be demoted or disabled, and owner changes are serialized | `test_last_owner_cannot_be_removed` |
| Departed admin keeps access | Membership is checked on every request; disabling applies immediately | `test_invited_admin_can_sign_in_and_is_cut_off_when_disabled` |
| Cross-tenant audit or team access | Organization-scoped queries; audit cursors signed and bound to organization and caller | `test_team_routes_are_tenant_scoped`, `test_audit_search_filters_and_paginates` |
| Unbounded audit export | Window of 31 days or less, at most 200,000 rows, explicit truncation marker, `no-store` | `test_audit_export_streams_ndjson_for_a_bounded_window` |
| Forged or edited license key | Ed25519 signature, fixed algorithm, issuer and audience, checked on every use; a missing state row never grants a trial | `test_forged_changed_or_foreign_keys_are_refused`, `test_a_missing_state_row_is_not_a_new_trial` |
| Tenant changes or learns another tenant's plan use | Only an owner of every active organization may change the license; others see their own agents only | `test_one_tenant_cannot_manage_or_see_the_others` |
| Formula injection through exported names | CSV cells that start like a formula are quoted | `test_csv_cells_never_run_as_formulas` |
| Kubernetes egress bypass | NetworkPolicy: the gateway reaches only DNS, the proxy, the database and Vault; the proxy reaches only public addresses on approved ports | chart `networkpolicy.yaml`; CI `helm` job (kubeconform strict, Kubernetes 1.27 and 1.30) |
| Tampered release image | Keyless cosign signature, SBOM and provenance attestations; chart pins by digest | `.github/workflows/release.yml` |

## Release 0.9 threat-model notes (admin console)

| Threat | Control | Evidence |
|---|---|---|
| Script injection through tool descriptions, schemas or arguments | Rendered only as escaped text in an *untrusted* block; no `dangerouslySetInnerHTML`; CSP `script-src 'self'` with no inline code or `eval` | `test_admin_ui_serving.py`; CI `admin-ui` job (bundle check); e2e `Console` asserts zero CSP violations |
| Token theft by an exfiltrating script | CSP `connect-src` limited to the gateway and the IdP; tokens in per-tab `sessionStorage`; no refresh token in the browser | `test_every_admin_response_is_hardened` and e2e |
| Clickjacking | `frame-ancestors 'none'` and `X-Frame-Options: DENY` | `test_admin_ui_serving.py` |
| CSRF | No cookies; bearer tokens only | ADR 0012 |
| Authorization-code interception | Authorization Code + PKCE (S256), public client, exact redirect URI | dev issuer enforces S256; e2e sign-in |
| UI shows actions the role lacks | The UI only hides buttons; the API re-authorizes every call | e2e `test_auditor_is_read_only_but_sees_everything` |
| Cross-tenant data in the browser | Organization header checked against membership on every call | e2e `test_other_tenants_records_are_invisible_in_the_browser` |
| Path traversal in static serving | Resolved path must stay inside the build directory | `test_admin_ui_serving.py` traversal cases |

## Release 1.1 threat-model notes (built-in sign-in and demo)

Design: [ADR 0013](adr/0013-built-in-admin-sign-in.md).

| Threat | Control | Remaining risk |
|---|---|---|
| Password guessing | Growing account lockout, capped concurrent hashing, 12-character minimum, audited lockouts | No MFA and no per-address limit. Put a rate limit or VPN in front of `/admin`, or use SSO, if the console is public. |
| Finding out who has an account | The same answer and the same hashing work for unknown, wrong and locked accounts | A known administrator's email can be used to keep the account locked. Open sessions and the CLI are not affected. |
| Stolen database | scrypt hashes; only digests of session tokens | Weak passwords can still be guessed offline. |
| Stolen session token | `sessionStorage`, strict CSP, expiry, sign-out on the server | Valid until it expires or is revoked. |
| Taking over an account through an invitation | An account that exists in another organization can't be invited or reset from the console | Whoever creates an account sees its temporary password until it is changed. |
| Passwords in logs or errors | Validation errors on these endpoints never repeat the input | — |
| The demo running in production | Refuses to start without `ASG_DEMO=1`, `APP_ENV=local` and an empty or demo-only database; published on loopback only | The demo login is public by design. |
