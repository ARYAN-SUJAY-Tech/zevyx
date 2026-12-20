"""Tool governance API: discovery, proposals, tools, versions, dry-run (WP7.2/7.3).

Role mapping (ADR 0010): ``owner``/``admin`` manage (register, discover,
propose, revoke); ``owner``/``admin``/``operator`` approve and activate;
``auditor`` reads. Every route is scoped to the administrator's organization;
another tenant's identifiers return 404, never 403.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.upstreams import load_upstream
from app.auth.admin import require_admin_roles
from app.auth.principals import AdminPrincipal
from app.authorization.service import evaluate_tool_operation
from app.core.config import Settings, get_settings
from app.database.models import (
    Agent,
    Permission,
    Tool,
    ToolPermissionRequirement,
    ToolProposal,
    ToolVersion,
    UpstreamServer,
)
from app.database.session import get_db_session
from app.governance.common import (
    APPROVE_ROLES,
    MANAGE_ROLES,
    READ_ROLES,
    GovernanceError,
    add_governance_event,
    etag,
    not_found,
    require_revision,
)
from app.governance.definitions import diff, pinned_document, skeleton
from app.governance.discovery import record_discovery
from app.governance.lifecycle import (
    activate_version,
    approve_version,
    load_tool,
    load_version,
    propose_version,
    reject_proposal,
    revoke_version,
    tool_snapshot,
)
from app.licensing import is_agent_paused
from app.mcp_gateway.resources import (
    ResourceResolutionError,
    resolve_operation,
    resolve_resource_id,
)
from app.mcp_gateway.schemas import ToolSchemaError, validate_tool_arguments_async
from app.mcp_gateway.upstream import UpstreamCallError, UpstreamEndpointError
from app.schemas.governance import (
    DryRunRequest,
    ProposalRead,
    Reason,
    ToolCreate,
    ToolRead,
    ToolUpdate,
    VersionApprove,
    VersionPropose,
    VersionRead,
)
from app.upstream_secrets.providers import SecretError

router = APIRouter(prefix="/api/v1", tags=["tool-governance"])


def _tool(tool: Tool, response: Response | None = None) -> dict[str, Any]:
    if response is not None:
        response.headers["ETag"] = etag(tool.revision)
    return ToolRead.model_validate(tool).model_dump(mode="json")


def _version(version: ToolVersion) -> dict[str, Any]:
    return VersionRead.model_validate(version).model_dump(mode="json")


def _version_document(tool: Tool, version: ToolVersion) -> dict[str, Any]:
    return pinned_document(
        name=tool.upstream_name,
        description=version.description,
        input_schema=version.input_schema,
        output_schema=version.output_schema,
        annotations=version.annotations,
    )


async def _active_version(session: AsyncSession, tool: Tool) -> ToolVersion | None:
    if tool.active_version_id is None:
        return None
    version: ToolVersion | None = await session.scalar(
        select(ToolVersion).where(ToolVersion.id == tool.active_version_id)
    )
    return version


# --- Discovery and proposals -------------------------------------------------


@router.post("/upstream-servers/{upstream_id}/discover-tools")
async def discover(
    upstream_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_admin_roles(*MANAGE_ROLES)),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """List the upstream's tools now: records proposals and checks drift."""
    upstream = await load_upstream(session, principal, upstream_id)
    if upstream.status == "revoked" or not upstream.endpoint_url:
        raise GovernanceError(409, "UPSTREAM_REVOKED")
    try:
        result = await record_discovery(
            session,
            upstream=upstream,
            settings=settings,
            principal=principal,
            request=request,
            resolver=getattr(request.app.state, "credential_resolver", None),
        )
    except SecretError as exc:
        raise GovernanceError(
            409, "UPSTREAM_CREDENTIAL_UNAVAILABLE", reason_code=exc.reason_code
        ) from None
    except UpstreamEndpointError as exc:
        raise GovernanceError(422, "DESTINATION_REJECTED", reason_code=exc.reason_code) from None
    except UpstreamCallError as exc:
        raise GovernanceError(502, "DISCOVERY_FAILED", reason_code=exc.reason_code) from None
    await session.commit()
    return {"data": result.as_dict()}


@router.get("/tool-proposals")
async def list_proposals(
    status_filter: str | None = Query(default=None, alias="status"),
    upstream_server_id: uuid.UUID | None = None,
    principal: AdminPrincipal = Depends(require_admin_roles(*READ_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    statement = select(ToolProposal).where(
        ToolProposal.organization_id == principal.organization_id
    )
    if status_filter is not None:
        if status_filter not in {"pending", "accepted", "rejected"}:
            raise GovernanceError(422, "INVALID_STATUS_FILTER")
        statement = statement.where(ToolProposal.status == status_filter)
    if upstream_server_id is not None:
        statement = statement.where(ToolProposal.upstream_server_id == upstream_server_id)
    rows = await session.scalars(
        statement.order_by(ToolProposal.last_seen_at.desc(), ToolProposal.id).limit(200)
    )
    return {
        "data": {
            "items": [ProposalRead.model_validate(row).model_dump(mode="json") for row in rows],
            "next_cursor": None,
        }
    }


@router.get("/tool-proposals/{proposal_id}")
async def get_proposal(
    proposal_id: uuid.UUID,
    principal: AdminPrincipal = Depends(require_admin_roles(*READ_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Review view: the untrusted definition, its flags and a diff.

    The diff compares against the active pinned version of any tool mapped to
    the same upstream tool, otherwise against the previous proposal.
    """
    proposal = await session.scalar(
        select(ToolProposal).where(
            ToolProposal.id == proposal_id,
            ToolProposal.organization_id == principal.organization_id,
        )
    )
    if proposal is None:
        raise not_found("TOOL_PROPOSAL_NOT_FOUND")
    baseline: dict[str, Any] | None = None
    baseline_kind: str | None = None
    active = await session.execute(
        select(Tool, ToolVersion)
        .join(ToolVersion, ToolVersion.id == Tool.active_version_id)
        .where(
            Tool.organization_id == principal.organization_id,
            Tool.upstream_server_id == proposal.upstream_server_id,
            Tool.upstream_name == proposal.upstream_name,
        )
        .limit(1)
    )
    row = active.first()
    if row is not None:
        baseline = _version_document(row[0], row[1])
        baseline_kind = "active_version"
    elif proposal.previous_proposal_id is not None:
        baseline = await session.scalar(
            select(ToolProposal.definition).where(ToolProposal.id == proposal.previous_proposal_id)
        )
        baseline_kind = "previous_proposal"
    data = ProposalRead.model_validate(proposal).model_dump(mode="json")
    # The definition is returned as data for review; clients must render it as
    # untrusted text and never interpret it.
    data["definition"] = proposal.definition
    data["diff_against"] = baseline_kind
    data["diff"] = diff(baseline, proposal.definition) if baseline is not None else None
    return {"data": data}


@router.post("/tool-proposals/{proposal_id}/reject")
async def reject(
    proposal_id: uuid.UUID,
    payload: Reason,
    request: Request,
    principal: AdminPrincipal = Depends(require_admin_roles(*MANAGE_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    proposal = await reject_proposal(
        session,
        request=request,
        principal=principal,
        proposal_id=proposal_id,
        reason=payload.reason,
    )
    await session.commit()
    return {"data": ProposalRead.model_validate(proposal).model_dump(mode="json")}


# --- Tools -------------------------------------------------------------------


@router.post("/tools", status_code=status.HTTP_201_CREATED)
async def create_tool(
    payload: ToolCreate,
    request: Request,
    response: Response,
    principal: AdminPrincipal = Depends(require_admin_roles(*MANAGE_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    upstream = await load_upstream(session, principal, payload.upstream_server_id)
    if upstream.status == "revoked":
        raise GovernanceError(409, "UPSTREAM_REVOKED")
    existing = (
        await session.scalars(
            select(Tool.public_name).where(Tool.organization_id == principal.organization_id)
        )
    ).all()
    if payload.public_name in existing:
        raise GovernanceError(409, "PUBLIC_NAME_IN_USE")
    lookalikes = [name for name in existing if skeleton(name) == skeleton(payload.public_name)]
    if lookalikes:
        # Agents choose tools by name: a confusable name is a spoofing vector.
        raise GovernanceError(409, "LOOKALIKE_PUBLIC_NAME", conflicts_with=lookalikes[:5])
    tool = Tool(
        id=uuid.uuid4(),
        organization_id=principal.organization_id,
        upstream_server_id=upstream.id,
        public_name=payload.public_name,
        upstream_name=payload.upstream_name,
        description=None,
        input_schema={"type": "object"},
        status="disabled",
        risk_class=payload.risk_class,
        timeout_ms=payload.timeout_ms,
        configuration={},
        revision=1,
    )
    session.add(tool)
    await session.flush()
    add_governance_event(
        session,
        request=request,
        principal=principal,
        organization_id=principal.organization_id,
        event_type="tool.created",
        reason=payload.reason,
        resource_kind="tool",
        resource_id=tool.id,
        after=tool_snapshot(tool),
        tool_id=tool.id,
    )
    await session.commit()
    await session.refresh(tool)
    return {"data": _tool(tool, response)}


@router.get("/tools")
async def list_tools(
    principal: AdminPrincipal = Depends(require_admin_roles(*READ_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    rows = await session.scalars(
        select(Tool)
        .where(Tool.organization_id == principal.organization_id)
        .order_by(Tool.public_name)
        .limit(200)
    )
    return {"data": {"items": [_tool(row) for row in rows], "next_cursor": None}}


@router.get("/tools/{tool_id}")
async def get_tool(
    tool_id: uuid.UUID,
    response: Response,
    principal: AdminPrincipal = Depends(require_admin_roles(*READ_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    return {"data": _tool(await load_tool(session, principal, tool_id), response)}


@router.patch("/tools/{tool_id}")
async def update_tool(
    tool_id: uuid.UUID,
    payload: ToolUpdate,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    principal: AdminPrincipal = Depends(require_admin_roles(*MANAGE_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    tool = await load_tool(session, principal, tool_id, for_update=True)
    require_revision(if_match, tool.revision)
    changes = payload.model_dump(exclude_unset=True, exclude={"reason"})
    changes = {key: value for key, value in changes.items() if value is not None}
    if not changes:
        raise GovernanceError(422, "EMPTY_UPDATE")
    before = tool_snapshot(tool)
    for key, value in changes.items():
        setattr(tool, key, value)
    tool.revision += 1
    add_governance_event(
        session,
        request=request,
        principal=principal,
        organization_id=principal.organization_id,
        event_type="tool.updated",
        reason=payload.reason,
        resource_kind="tool",
        resource_id=tool.id,
        before=before,
        after=tool_snapshot(tool),
        tool_id=tool.id,
    )
    await session.commit()
    await session.refresh(tool)
    return {"data": _tool(tool, response)}


async def _set_tool_status(
    tool_id: uuid.UUID,
    target: str,
    payload: Reason,
    request: Request,
    response: Response,
    if_match: str | None,
    principal: AdminPrincipal,
    session: AsyncSession,
) -> dict[str, Any]:
    tool = await load_tool(session, principal, tool_id, for_update=True)
    require_revision(if_match, tool.revision)
    if tool.status == target:
        raise GovernanceError(409, "TOOL_ALREADY_IN_STATE")
    if target == "active":
        active = await _active_version(session, tool)
        if active is None or active.state != "active":
            raise GovernanceError(409, "ACTIVE_VERSION_REQUIRED")
    before = tool_snapshot(tool)
    tool.status = target
    tool.revision += 1
    add_governance_event(
        session,
        request=request,
        principal=principal,
        organization_id=principal.organization_id,
        event_type="tool.enabled" if target == "active" else "tool.disabled",
        reason=payload.reason,
        resource_kind="tool",
        resource_id=tool.id,
        before=before,
        after=tool_snapshot(tool),
        tool_id=tool.id,
    )
    await session.commit()
    await session.refresh(tool)
    return {"data": _tool(tool, response)}


@router.post("/tools/{tool_id}/enable")
async def enable_tool(
    tool_id: uuid.UUID,
    payload: Reason,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    principal: AdminPrincipal = Depends(require_admin_roles(*APPROVE_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    return await _set_tool_status(
        tool_id, "active", payload, request, response, if_match, principal, session
    )


@router.post("/tools/{tool_id}/disable")
async def disable_tool(
    tool_id: uuid.UUID,
    payload: Reason,
    request: Request,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    principal: AdminPrincipal = Depends(require_admin_roles(*APPROVE_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    return await _set_tool_status(
        tool_id, "disabled", payload, request, response, if_match, principal, session
    )


# --- Versions ----------------------------------------------------------------


@router.get("/tools/{tool_id}/versions")
async def list_versions(
    tool_id: uuid.UUID,
    principal: AdminPrincipal = Depends(require_admin_roles(*READ_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    tool = await load_tool(session, principal, tool_id)
    rows = await session.scalars(
        select(ToolVersion)
        .where(
            ToolVersion.organization_id == principal.organization_id,
            ToolVersion.tool_id == tool.id,
        )
        .order_by(ToolVersion.version_number.desc())
    )
    return {"data": {"items": [_version(row) for row in rows], "next_cursor": None}}


@router.get("/tools/{tool_id}/versions/{version_id}")
async def get_version(
    tool_id: uuid.UUID,
    version_id: uuid.UUID,
    principal: AdminPrincipal = Depends(require_admin_roles(*READ_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    tool = await load_tool(session, principal, tool_id)
    version = await load_version(session, principal, tool, version_id)
    active = await _active_version(session, tool)
    data = _version(version)
    data["diff_against_active"] = (
        diff(_version_document(tool, active), _version_document(tool, version))
        if active is not None and active.id != version.id
        else None
    )
    # The permission and resource type belong to the tool's operation, not the version.
    requirement = (
        await session.execute(
            select(Permission.code, ToolPermissionRequirement.resource_type)
            .join(Permission, Permission.id == ToolPermissionRequirement.permission_id)
            .where(
                ToolPermissionRequirement.organization_id == principal.organization_id,
                ToolPermissionRequirement.tool_id == tool.id,
                ToolPermissionRequirement.operation
                == version.configuration.get("authorization", {}).get("operation"),
            )
        )
    ).first()
    data["access"] = (
        {"permission_code": requirement[0], "resource_type": requirement[1]}
        if requirement is not None
        else None
    )
    return {"data": data}


@router.post("/tools/{tool_id}/versions", status_code=status.HTTP_201_CREATED)
async def create_version(
    tool_id: uuid.UUID,
    payload: VersionPropose,
    request: Request,
    principal: AdminPrincipal = Depends(require_admin_roles(*MANAGE_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    version = await propose_version(
        session, request=request, principal=principal, tool_id=tool_id, payload=payload
    )
    await session.commit()
    await session.refresh(version)
    return {"data": _version(version)}


@router.post("/tools/{tool_id}/versions/{version_id}/approve")
async def approve(
    tool_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: VersionApprove,
    request: Request,
    principal: AdminPrincipal = Depends(require_admin_roles(*APPROVE_ROLES)),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    version = await approve_version(
        session,
        request=request,
        principal=principal,
        settings=settings,
        tool_id=tool_id,
        version_id=version_id,
        definition_digest=payload.definition_digest,
        reason=payload.reason,
    )
    await session.commit()
    return {"data": _version(version)}


@router.post("/tools/{tool_id}/versions/{version_id}/activate")
async def activate(
    tool_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: Reason,
    request: Request,
    response: Response,
    principal: AdminPrincipal = Depends(require_admin_roles(*APPROVE_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Activate an approved version, or roll back to a deprecated one."""
    tool = await activate_version(
        session,
        request=request,
        principal=principal,
        tool_id=tool_id,
        version_id=version_id,
        reason=payload.reason,
    )
    await session.commit()
    await session.refresh(tool)
    return {"data": _tool(tool, response)}


@router.post("/tools/{tool_id}/versions/{version_id}/revoke")
async def revoke(
    tool_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: Reason,
    request: Request,
    principal: AdminPrincipal = Depends(require_admin_roles(*MANAGE_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    version = await revoke_version(
        session,
        request=request,
        principal=principal,
        tool_id=tool_id,
        version_id=version_id,
        reason=payload.reason,
    )
    await session.commit()
    return {"data": _version(version)}


# --- Dry run -----------------------------------------------------------------


@router.post("/tools/{tool_id}/dry-run")
async def dry_run(
    tool_id: uuid.UUID,
    payload: DryRunRequest,
    request: Request,
    principal: AdminPrincipal = Depends(require_admin_roles(*READ_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Explain what a call would do, without contacting the upstream.

    Uses the same extraction rule and authorization evaluator as runtime
    calls. It writes one admin audit event and never an agent decision event.
    """
    tool = await load_tool(session, principal, tool_id)
    if payload.version_id is not None:
        version = await load_version(session, principal, tool, payload.version_id)
    else:
        active = await _active_version(session, tool)
        if active is None:
            raise GovernanceError(409, "ACTIVE_VERSION_REQUIRED")
        version = active
    agent = await session.scalar(
        select(Agent).where(
            Agent.id == payload.agent_id, Agent.organization_id == principal.organization_id
        )
    )
    if agent is None:
        raise not_found("AGENT_NOT_FOUND")
    upstream_status = await session.scalar(
        select(UpstreamServer.status).where(UpstreamServer.id == tool.upstream_server_id)
    )

    result: dict[str, Any] = {
        "tool_id": str(tool.id),
        "version_id": str(version.id),
        "version_state": version.state,
        "tool_status": tool.status,
        "upstream_status": upstream_status,
        "agent_status": agent.status,
        "agent_paused": await is_agent_paused(session, agent.id),
        "arguments_valid": True,
        "argument_error": None,
        "operation": None,
        "permission_code": None,
        "resource_type": None,
        "resource_id": None,
        "allowed": False,
        "reason_code": None,
        "would_dispatch": False,
    }
    try:
        await validate_tool_arguments_async(version.input_schema, payload.arguments)
    except ToolSchemaError as exc:
        result["arguments_valid"] = False
        result["argument_error"] = str(exc)
    try:
        operation = resolve_operation(version.configuration)
        result["operation"] = operation
    except ResourceResolutionError:
        operation = ""
    try:
        result["resource_id"] = resolve_resource_id(version.configuration, payload.arguments)
    except ResourceResolutionError:
        result["resource_id"] = None

    evaluation = await evaluate_tool_operation(
        session,
        organization_id=principal.organization_id,
        agent_id=agent.id,
        tool_id=tool.id,
        operation=operation,
        resource_id=result["resource_id"],
        require_active_tool=False,
    )
    decision = evaluation.result.decision
    if operation:
        mapping = await session.execute(
            select(ToolPermissionRequirement.resource_type, Permission.code)
            .join(Permission, Permission.id == ToolPermissionRequirement.permission_id)
            .where(
                ToolPermissionRequirement.organization_id == principal.organization_id,
                ToolPermissionRequirement.tool_id == tool.id,
                ToolPermissionRequirement.operation == operation,
            )
        )
        mapped = mapping.first()
        if mapped is not None:
            result["resource_type"], result["permission_code"] = mapped
    result["allowed"] = decision.allowed
    result["reason_code"] = evaluation.reason_code
    result["would_dispatch"] = bool(
        decision.allowed
        and result["arguments_valid"]
        and agent.status == "active"
        and not result["agent_paused"]
        and tool.status == "active"
        and upstream_status == "active"
        and version.state == "active"
        and tool.active_version_id == version.id
    )
    add_governance_event(
        session,
        request=request,
        principal=principal,
        organization_id=principal.organization_id,
        event_type="tool.dry_run",
        reason=None,
        resource_kind="tool",
        resource_id=tool.id,
        reason_code=evaluation.reason_code,
        tool_id=tool.id,
        tool_version_id=version.id,
        extra={
            "agent_id": str(agent.id),
            "allowed": decision.allowed,
            "would_dispatch": result["would_dispatch"],
            "resource_reference_hash": (
                hashlib.sha256(result["resource_id"].encode("utf-8")).hexdigest()
                if result["resource_id"]
                else None
            ),
        },
    )
    await session.commit()
    return {"data": result}
