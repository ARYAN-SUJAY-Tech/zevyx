# Engineering documentation

**Operators start with [Getting started](getting-started.md)** and, on
Kubernetes, [Deploying with Helm](deploy-kubernetes.md). The web console is
set up with [Admin console](admin-ui.md). New versions:
[Upgrading](upgrading.md). Trial, license keys
and agent limits: [Licensing](licensing.md).

Licensing: [LICENSE](../LICENSE). Release history: [CHANGELOG](../CHANGELOG.md).
Vulnerability reports: [SECURITY.md](../SECURITY.md). Contributors:
[Development notes](development.md).

The Phase 1 design contract is maintained in these documents:

- [Architecture](architecture.md)
- [Requirements](requirements.md)
- [Security model](security-model.md)
- [Database schema](database-schema.md)
- [API specification](api-specification.md)
- [MCP integration](mcp-integration.md)
- [Phase 1 test plan](phase-1-test-plan.md)
- [Configuration reference](configuration.md)
- [Migration notes](migrations.md)
- [Operator runbook: MCP data plane](operations/runbook.md)
- [Control plane: onboarding tools through the API](control-plane.md)
- [Milestone 6 review and release evidence](m6-review.md)

Architecture decisions are recorded under [`adr/`](adr/). If an implementation
requires resolving an open security-sensitive decision, record it in an ADR
before relying on that decision in authorization or execution code.

Milestone 4 request authentication and tenant-scoping rationale: [ADR 0004](adr/0004-authentication-and-tenant-scoping.md).

Milestone 6 hardening decisions: [ADR 0007 egress enforcement](adr/0007-egress-enforcement.md),
[ADR 0008 invocation outcome model](adr/0008-invocation-outcome-model.md),
[ADR 0009 active tool versions and discovery](adr/0009-active-tool-versions-and-discovery.md).

Milestone 7 control plane and tool definition integrity:
[ADR 0010](adr/0010-control-plane-and-tool-definition-integrity.md).
Milestone 8 upstream secrets and production connectivity:
[ADR 0011](adr/0011-upstream-secrets-and-production-connectivity.md).
Admin web console: [ADR 0012](adr/0012-admin-web-ui.md), and its reports:
[ADR 0015](adr/0015-reports-from-the-audit-trail.md).
Product name: [ADR 0014](adr/0014-product-name.md) and
[ADR 0016](adr/0016-repository-and-image-name.md).
Built-in administrator sign-in: [ADR 0013](adr/0013-built-in-admin-sign-in.md).
License keys and agent limits: [ADR 0017](adr/0017-license-keys-and-agent-limits.md).
