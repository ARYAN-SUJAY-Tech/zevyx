"""License key and active-agent limit (ADR 0017).

The plan covers the whole installation, so only someone who owns every active
organization may change it here; ``app.cli.license`` does the same on the
server. Other administrators see the plan and their own organization's agents,
never another tenant's numbers.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import licensing
from app.auth.admin import get_admin_principal, require_admin_roles
from app.auth.principals import AdminPrincipal
from app.database.models import AdminMembership, Agent, AuditEvent, LicenseState, Organization
from app.database.session import get_db_session
from app.governance.common import GovernanceError, correlation_id, not_found

router = APIRouter(prefix="/api/v1", tags=["license"])


class LicenseInstall(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=licensing.MAX_KEY_LENGTH + 500)
    # Required to install a key that would pause agents that run today.
    accept_pausing: bool = False


async def _owns_installation(session: AsyncSession, principal: AdminPrincipal) -> bool:
    owned = select(AdminMembership.organization_id).where(
        AdminMembership.admin_user_id == principal.admin_user_id,
        AdminMembership.role == "owner",
        AdminMembership.status == "active",
    )
    other = await session.scalar(
        select(Organization.id)
        .where(Organization.status == "active", Organization.id.not_in(owned))
        .limit(1)
    )
    return principal.role == "owner" and other is None


async def _require_installation_owner(session: AsyncSession, principal: AdminPrincipal) -> None:
    if not await _owns_installation(session, principal):
        raise GovernanceError(403, "INSTALLATION_OWNER_REQUIRED")


async def _describe(session: AsyncSession, principal: AdminPrincipal) -> dict[str, Any]:
    status = licensing.status_of(await licensing.load_state(session))
    manages = await _owns_installation(session, principal)
    paused_ids = await licensing.paused_agent_ids(session, status)
    paused = []
    if paused_ids:
        rows = await session.execute(
            select(Agent.id, Agent.name)
            .where(Agent.organization_id == principal.organization_id, Agent.id.in_(paused_ids))
            .order_by(Agent.name)
        )
        paused = [{"id": str(agent_id), "name": name} for agent_id, name in rows.all()]
    current = status.license if status.mode != "personal" else None
    return {
        "mode": status.mode,
        "customer": current.customer if current else None,
        "plan": current.plan if current else None,
        "license_id": current.license_id if current else None,
        "agent_limit": status.running_limit,
        "activation_limit": status.activation_limit,
        "personal_limit": licensing.PERSONAL_AGENTS,
        "ends_at": status.ends_at.isoformat() if status.ends_at else None,
        "pauses_at": status.pauses_at.isoformat() if status.pauses_at else None,
        "active_agents": await session.scalar(
            select(func.count())
            .select_from(Agent)
            .where(Agent.organization_id == principal.organization_id, Agent.status == "active")
        ),
        "installation_active_agents": (
            await licensing.count_active_agents(session) if manages else None
        ),
        "paused_agents": paused,
        "can_manage": manages,
    }


def license_event(
    organization_id: uuid.UUID, license_: licensing.License, **details: Any
) -> AuditEvent:
    return AuditEvent(
        organization_id=organization_id,
        event_type="license.installed",
        outcome="success",
        metadata_json={
            "license_id": license_.license_id,
            "customer": license_.customer,
            "plan": license_.plan,
            "agent_limit": license_.agents,
            "expires_at": license_.expires_at.isoformat(),
        },
        **details,
    )


async def install_key(
    session: AsyncSession, text: str, *, accept_pausing: bool = False
) -> licensing.License:
    """Store a verified, unexpired key. The caller records it and commits."""
    try:
        license_ = licensing.read_key(text)
    except licensing.LicenseKeyError:
        raise GovernanceError(422, "LICENSE_KEY_INVALID") from None
    now = datetime.now(UTC)
    if license_.expires_at <= now:
        raise GovernanceError(422, "LICENSE_KEY_EXPIRED")
    state = await licensing.load_state(session, lock=True)
    before = licensing.status_of(state, now).running_limit
    active = await licensing.count_active_agents(session)

    def paused(limit: int | None) -> int:
        return 0 if limit is None else max(0, active - limit)

    if paused(license_.agents) > paused(before) and not accept_pausing:
        raise GovernanceError(
            409,
            "LICENSE_WOULD_PAUSE_AGENTS",
            limit=license_.agents,
            paused_agents=paused(license_.agents),
        )
    if state is None:
        # Never recreated with a fresh trial: it is marked as long over.
        state = LicenseState(id=1, trial_started_at=datetime.fromtimestamp(0, UTC))
        session.add(state)
    state.license_key = "".join(text.split())
    state.license_installed_at = now
    return license_


async def active_organizations(session: AsyncSession) -> list[uuid.UUID]:
    rows = await session.scalars(select(Organization.id).where(Organization.status == "active"))
    return list(rows.all())


@router.get("/license")
async def get_license(
    principal: AdminPrincipal = Depends(get_admin_principal),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    return {"data": await _describe(session, principal)}


@router.put("/license")
async def put_license(
    payload: LicenseInstall,
    request: Request,
    principal: AdminPrincipal = Depends(require_admin_roles("owner")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _require_installation_owner(session, principal)
    license_ = await install_key(session, payload.key, accept_pausing=payload.accept_pausing)
    for organization_id in await active_organizations(session):
        session.add(
            license_event(
                organization_id,
                license_,
                actor_type="admin",
                actor_id=principal.admin_user_id,
                correlation_id=correlation_id(request),
                request_id=getattr(request.state, "request_id", None),
            )
        )
    await session.commit()
    return {"data": await _describe(session, principal)}


@router.post("/agents/{agent_id}/keep-running")
async def keep_running(
    agent_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_admin_roles("owner")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Put an agent first in line, so another one above the limit is paused instead."""
    await _require_installation_owner(session, principal)
    agent = await session.scalar(
        select(Agent).where(
            Agent.id == agent_id, Agent.organization_id == principal.organization_id
        )
    )
    if agent is None:
        raise not_found("AGENT_NOT_FOUND")
    if agent.status != "active":
        raise GovernanceError(409, "INVALID_AGENT_STATE")
    agent.license_priority_at = datetime.now(UTC)
    session.add(
        AuditEvent(
            organization_id=principal.organization_id,
            actor_type="admin",
            actor_id=principal.admin_user_id,
            agent_id=agent.id,
            event_type="license.agent_kept_running",
            outcome="success",
            correlation_id=correlation_id(request),
            request_id=getattr(request.state, "request_id", None),
            metadata_json={"agent_name": agent.name},
        )
    )
    await session.commit()
    return {"data": await _describe(session, principal)}
