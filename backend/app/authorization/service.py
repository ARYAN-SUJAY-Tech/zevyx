"""Database-backed authorization orchestration.

The service resolves trusted tool-operation requirements, loads current
organization-scoped grants, evaluates them, and appends a minimized audit
record. The service commits its dedicated authorization transaction before
returning, making the decision audit durable before protected execution.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import licensing
from app.auth.principals import AgentPrincipal
from app.authorization.engine import (
    AuthorizationRequest,
    AuthorizationResult,
    Effect,
    PermissionEffect,
    PolicyRule,
    ScopedGrant,
    evaluate_authorization,
)
from app.database.models import (
    Agent,
    AgentCredential,
    AgentPermissionGrant,
    AgentRoleAssignment,
    AuditEvent,
    Organization,
    Permission,
    Policy,
    RolePermission,
    Tool,
    ToolPermissionRequirement,
    UpstreamServer,
)


class AuthorizationAuditError(RuntimeError):
    """Raised when an authorization decision cannot be appended to audit."""


async def authorize_tool_operation(
    session: AsyncSession,
    *,
    principal: AgentPrincipal,
    tool_id: uuid.UUID,
    operation: str,
    resource_id: str | None = None,
    resource_namespace: str | None = None,
    correlation_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> AuthorizationResult:
    """Authorize one tool operation using only gateway-owned requirements.

    The permission code is resolved from ``tool_permission_requirements``;
    it is never accepted from the agent. Agent, credential, organization,
    tool, and upstream status are rechecked from the database. The service
    commits a dedicated authorization transaction before returning; callers
    must not reuse this session for unrelated uncommitted work.
    """
    now = datetime.now(UTC)
    correlation = correlation_id or uuid.uuid4()

    identity_is_active = await session.scalar(
        select(AgentCredential.id)
        .join(
            Agent,
            (Agent.id == AgentCredential.agent_id)
            & (Agent.organization_id == AgentCredential.organization_id),
        )
        .join(Organization, Organization.id == Agent.organization_id)
        .where(
            AgentCredential.id == principal.credential_id,
            AgentCredential.agent_id == principal.agent_id,
            AgentCredential.organization_id == principal.organization_id,
            AgentCredential.status == "active",
            (AgentCredential.expires_at.is_(None)) | (AgentCredential.expires_at > now),
            (AgentCredential.revokes_at.is_(None)) | (AgentCredential.revokes_at > now),
            Agent.status == "active",
            Organization.status == "active",
        )
    )
    if identity_is_active is None:
        return await _audit_result(
            session,
            principal=principal,
            result=_deny(
                principal.organization_id, principal.agent_id, now, resource_id, resource_namespace
            ),
            correlation_id=correlation,
            request_id=request_id,
            resource_id=resource_id,
            resource_namespace=resource_namespace,
            reason_override="PRINCIPAL_INACTIVE_OR_CREDENTIAL_INVALID",
        )

    if await licensing.is_agent_paused(session, principal.agent_id, now):
        return await _audit_result(
            session,
            principal=principal,
            result=_deny(
                principal.organization_id, principal.agent_id, now, resource_id, resource_namespace
            ),
            correlation_id=correlation,
            request_id=request_id,
            tool_id=tool_id,
            resource_id=resource_id,
            resource_namespace=resource_namespace,
            reason_override=licensing.PAUSED_REASON,
        )

    evaluation = await evaluate_tool_operation(
        session,
        organization_id=principal.organization_id,
        agent_id=principal.agent_id,
        tool_id=tool_id,
        operation=operation,
        resource_id=resource_id,
        resource_namespace=resource_namespace,
        now=now,
    )
    return await _audit_result(
        session,
        principal=principal,
        result=evaluation.result,
        correlation_id=correlation,
        request_id=request_id,
        tool_id=evaluation.audit_tool_id,
        resource_id=resource_id,
        resource_namespace=resource_namespace,
        reason_override=evaluation.reason_override,
    )


@dataclass(frozen=True, slots=True)
class ToolOperationEvaluation:
    result: AuthorizationResult
    reason_override: str | None
    audit_tool_id: uuid.UUID | None

    @property
    def reason_code(self) -> str:
        return self.reason_override or self.result.decision.reason_code


def _deny(
    organization_id: uuid.UUID,
    agent_id: uuid.UUID,
    now: datetime,
    resource_id: str | None,
    resource_namespace: str | None,
    resource_type: str = "",
) -> AuthorizationResult:
    return evaluate_authorization(
        AuthorizationRequest(
            organization_id=organization_id,
            agent_id=agent_id,
            permission_code="",
            resource_type=resource_type,
            resource_id=resource_id,
            resource_namespace=resource_namespace,
        ),
        role_effects=[],
        scoped_grants=[],
        policies=[],
        evaluated_at=now,
    )


async def evaluate_tool_operation(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    agent_id: uuid.UUID,
    tool_id: uuid.UUID,
    operation: str,
    resource_id: str | None = None,
    resource_namespace: str | None = None,
    now: datetime | None = None,
    require_active_tool: bool = True,
) -> ToolOperationEvaluation:
    """Evaluate a decision without writing audit or checking credentials.

    Used by ``authorize_tool_operation`` (after the credential check, with
    audit) and by the control-plane dry-run (which audits as the admin).
    ``require_active_tool=False`` lets a dry-run evaluate a tool that is not
    yet active; the runtime path always requires an active tool and upstream.
    """
    now = now or datetime.now(UTC)
    tool_query = select(Tool.id).where(Tool.id == tool_id, Tool.organization_id == organization_id)
    if require_active_tool:
        tool_query = tool_query.join(
            UpstreamServer,
            (UpstreamServer.id == Tool.upstream_server_id)
            & (UpstreamServer.organization_id == Tool.organization_id),
        ).where(Tool.status == "active", UpstreamServer.status == "active")
    if await session.scalar(tool_query) is None:
        return ToolOperationEvaluation(
            _deny(organization_id, agent_id, now, resource_id, resource_namespace),
            "TOOL_NOT_AVAILABLE",
            None,
        )

    requirements = list(
        (
            await session.scalars(
                select(ToolPermissionRequirement).where(
                    ToolPermissionRequirement.organization_id == organization_id,
                    ToolPermissionRequirement.tool_id == tool_id,
                    ToolPermissionRequirement.operation == operation,
                )
            )
        ).all()
    )
    if len(requirements) != 1:
        return ToolOperationEvaluation(
            _deny(organization_id, agent_id, now, resource_id, resource_namespace),
            "TOOL_PERMISSION_MAPPING_MISSING_OR_AMBIGUOUS",
            tool_id,
        )

    requirement = requirements[0]
    permission = await session.scalar(
        select(Permission).where(Permission.id == requirement.permission_id)
    )
    if permission is None:
        return ToolOperationEvaluation(
            _deny(
                organization_id,
                agent_id,
                now,
                resource_id,
                resource_namespace,
                requirement.resource_type,
            ),
            "PERMISSION_CONFIGURATION_INVALID",
            tool_id,
        )

    request = AuthorizationRequest(
        organization_id=organization_id,
        agent_id=agent_id,
        permission_code=permission.code,
        resource_type=requirement.resource_type,
        resource_id=resource_id,
        resource_namespace=resource_namespace,
    )

    role_rows = await session.execute(
        select(RolePermission.effect)
        .join(
            AgentRoleAssignment,
            (AgentRoleAssignment.role_id == RolePermission.role_id)
            & (AgentRoleAssignment.organization_id == RolePermission.organization_id),
        )
        .where(
            AgentRoleAssignment.organization_id == organization_id,
            AgentRoleAssignment.agent_id == agent_id,
            (AgentRoleAssignment.expires_at.is_(None)) | (AgentRoleAssignment.expires_at > now),
            RolePermission.permission_id == permission.id,
        )
    )
    role_effects = [PermissionEffect(effect=cast(Effect, row[0])) for row in role_rows.all()]

    grant_rows = await session.scalars(
        select(AgentPermissionGrant).where(
            AgentPermissionGrant.organization_id == organization_id,
            AgentPermissionGrant.agent_id == agent_id,
            AgentPermissionGrant.permission_id == permission.id,
            AgentPermissionGrant.resource_type == requirement.resource_type,
            (AgentPermissionGrant.expires_at.is_(None)) | (AgentPermissionGrant.expires_at > now),
        )
    )
    scoped_grants = [
        ScopedGrant(
            effect=cast(Effect, grant.effect),
            resource_type=grant.resource_type,
            resource_scope=grant.resource_scope,
            expires_at=grant.expires_at,
        )
        for grant in grant_rows.all()
    ]

    policy_rows = await session.scalars(
        select(Policy).where(
            Policy.organization_id == organization_id,
            Policy.status == "active",
        )
    )
    policies = [
        PolicyRule(
            policy_id=policy.id,
            version_number=policy.version_number,
            effect=cast(Effect, policy.effect),
            definition=policy.policy_definition,
            priority=policy.priority,
        )
        for policy in policy_rows.all()
    ]

    decision = evaluate_authorization(
        request,
        role_effects=role_effects,
        scoped_grants=scoped_grants,
        policies=policies,
        evaluated_at=now,
    )
    return ToolOperationEvaluation(decision, None, tool_id)


async def _audit_result(
    session: AsyncSession,
    *,
    principal: AgentPrincipal,
    result: AuthorizationResult,
    correlation_id: uuid.UUID,
    request_id: str | None,
    tool_id: uuid.UUID | None = None,
    resource_id: str | None = None,
    resource_namespace: str | None = None,
    reason_override: str | None = None,
) -> AuthorizationResult:
    decision = result.decision
    if reason_override is not None:
        result = AuthorizationResult(
            decision=replace(decision, reason_code=reason_override),
            evaluated_at=result.evaluated_at,
        )
        decision = result.decision
    resource_reference = resource_id or resource_namespace
    reference_hash = (
        hashlib.sha256(resource_reference.encode("utf-8")).hexdigest()
        if resource_reference is not None
        else None
    )
    session.add(
        AuditEvent(
            organization_id=principal.organization_id,
            actor_type="agent",
            actor_id=principal.agent_id,
            agent_id=principal.agent_id,
            credential_id=principal.credential_id,
            event_type="authorization.decision",
            outcome="success" if decision.allowed else "denied",
            reason_code=reason_override or decision.reason_code,
            tool_id=tool_id,
            policy_id=decision.policy_id,
            policy_version=decision.policy_version,
            correlation_id=correlation_id,
            request_id=request_id,
            resource_type=decision.resource_type or None,
            resource_reference_hash=reference_hash,
            metadata_json={
                "permission_code": decision.permission_code,
                "resource_namespace_hash": (
                    hashlib.sha256(resource_namespace.encode("utf-8")).hexdigest()
                    if resource_namespace is not None
                    else None
                ),
            },
        )
    )
    try:
        await session.commit()
    except Exception as exc:
        await session.rollback()
        raise AuthorizationAuditError(
            "Authorization decision audit could not be persisted; protected execution is forbidden"
        ) from exc
    return result


# ---------------------------------------------------------------------------
# Discovery visibility (WP6.5)
# ---------------------------------------------------------------------------

MAX_DISCOVERY_EVALUATIONS = 10_000


@dataclass(frozen=True, slots=True)
class DiscoveryCandidate:
    tool_id: uuid.UUID
    operation: str


async def discoverable_tool_ids(
    session: AsyncSession,
    *,
    principal: AgentPrincipal,
    candidates: Sequence[DiscoveryCandidate],
) -> set[uuid.UUID]:
    """Return the candidate tools for which *some* invocation could be allowed.

    Visibility uses the same evaluator, grants, role effects, expiry and
    policies as ``authorize_tool_operation``. The MCP adapter authorizes by
    resource ID, so a tool is visible only if at least one resource ID from an
    allowlist allow grant evaluates to ``allowed``; explicit denies, role
    denies and deny policies therefore hide it. This is a usability filter
    only: ``tools/call`` remains authoritative and is re-evaluated in full.
    Discovery does not write audit events.
    """
    if not candidates:
        return set()
    now = datetime.now(UTC)
    if await licensing.is_agent_paused(session, principal.agent_id, now):
        return set()
    tool_ids = {candidate.tool_id for candidate in candidates}

    requirement_rows = await session.execute(
        select(ToolPermissionRequirement, Permission.code)
        .join(Permission, Permission.id == ToolPermissionRequirement.permission_id)
        .where(
            ToolPermissionRequirement.organization_id == principal.organization_id,
            ToolPermissionRequirement.tool_id.in_(tool_ids),
        )
    )
    requirements: dict[tuple[uuid.UUID, str], list[tuple[uuid.UUID, str, str]]] = {}
    for requirement, permission_code in requirement_rows.all():
        requirements.setdefault((requirement.tool_id, requirement.operation), []).append(
            (requirement.permission_id, permission_code, requirement.resource_type)
        )

    role_rows = await session.execute(
        select(RolePermission.permission_id, RolePermission.effect)
        .join(
            AgentRoleAssignment,
            (AgentRoleAssignment.role_id == RolePermission.role_id)
            & (AgentRoleAssignment.organization_id == RolePermission.organization_id),
        )
        .where(
            AgentRoleAssignment.organization_id == principal.organization_id,
            AgentRoleAssignment.agent_id == principal.agent_id,
            (AgentRoleAssignment.expires_at.is_(None)) | (AgentRoleAssignment.expires_at > now),
        )
    )
    role_effects: dict[uuid.UUID, list[PermissionEffect]] = {}
    for permission_id, effect in role_rows.all():
        role_effects.setdefault(permission_id, []).append(
            PermissionEffect(effect=cast(Effect, effect))
        )

    grant_rows = await session.scalars(
        select(AgentPermissionGrant).where(
            AgentPermissionGrant.organization_id == principal.organization_id,
            AgentPermissionGrant.agent_id == principal.agent_id,
            (AgentPermissionGrant.expires_at.is_(None)) | (AgentPermissionGrant.expires_at > now),
        )
    )
    grants: dict[tuple[uuid.UUID, str], list[ScopedGrant]] = {}
    for grant in grant_rows.all():
        grants.setdefault((grant.permission_id, grant.resource_type), []).append(
            ScopedGrant(
                effect=cast(Effect, grant.effect),
                resource_type=grant.resource_type,
                resource_scope=grant.resource_scope,
                expires_at=grant.expires_at,
            )
        )

    policy_rows = await session.scalars(
        select(Policy).where(
            Policy.organization_id == principal.organization_id,
            Policy.status == "active",
        )
    )
    policies = [
        PolicyRule(
            policy_id=policy.id,
            version_number=policy.version_number,
            effect=cast(Effect, policy.effect),
            definition=policy.policy_definition,
            priority=policy.priority,
        )
        for policy in policy_rows.all()
    ]

    visible: set[uuid.UUID] = set()
    evaluations = 0
    for candidate in candidates:
        mapped = requirements.get((candidate.tool_id, candidate.operation), [])
        if len(mapped) != 1:
            continue  # missing or ambiguous mapping denies at call time too
        permission_id, permission_code, resource_type = mapped[0]
        scoped = grants.get((permission_id, resource_type), [])
        resource_ids = sorted(
            {
                resource_id
                for grant in scoped
                if grant.effect == "allow" and grant.resource_scope.get("mode") == "allowlist"
                for resource_id in _allowlisted_ids(grant.resource_scope)
            }
        )
        for resource_id in resource_ids:
            evaluations += 1
            if evaluations > MAX_DISCOVERY_EVALUATIONS:
                # Fail closed for discovery; calls are still authorized normally.
                return visible
            decision = evaluate_authorization(
                AuthorizationRequest(
                    organization_id=principal.organization_id,
                    agent_id=principal.agent_id,
                    permission_code=permission_code,
                    resource_type=resource_type,
                    resource_id=resource_id,
                ),
                role_effects=role_effects.get(permission_id, []),
                scoped_grants=scoped,
                policies=policies,
                evaluated_at=now,
            )
            if decision.decision.allowed:
                visible.add(candidate.tool_id)
                break
    return visible


def _allowlisted_ids(scope: dict[str, object]) -> list[str]:
    resource_ids = scope.get("resource_ids")
    if not isinstance(resource_ids, list):
        return []
    return [item for item in resource_ids if isinstance(item, str) and item.strip()]
