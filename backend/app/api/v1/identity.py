from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__, licensing
from app.auth.admin import get_admin_identity, get_admin_principal, require_admin_roles
from app.auth.principals import AdminIdentity, AdminPrincipal
from app.core.config import Settings, get_settings
from app.database.models import AdminMembership, AdminUser, Agent, AgentCredential, Organization
from app.database.session import get_db_session
from app.repositories.tenant import TenantScopedRepository
from app.schemas.identity import (
    AgentCreate,
    AgentRead,
    AgentUpdate,
    CredentialIssue,
    CredentialIssued,
    CredentialRead,
    CredentialRotate,
    OrganizationRead,
)
from app.services.audit import add_audit_event
from app.services.credentials import issue_credential

router = APIRouter(prefix="/api/v1", tags=["identity"])


def _correlation_id(request: Request) -> uuid.UUID:
    value = getattr(request.state, "correlation_id", None)
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return uuid.uuid4()


def _audit(
    session: AsyncSession,
    request: Request,
    principal: AdminPrincipal,
    event_type: str,
    *,
    agent_id: uuid.UUID | None = None,
    credential_id: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    add_audit_event(
        session,
        organization_id=principal.organization_id,
        actor_id=principal.admin_user_id,
        event_type=event_type,
        correlation_id=_correlation_id(request),
        request_id=getattr(request.state, "request_id", None),
        agent_id=agent_id,
        credential_id=credential_id,
        metadata=metadata,
    )


async def _get_agent(
    session: AsyncSession, principal: AdminPrincipal, agent_id: uuid.UUID
) -> Agent:
    agent = await TenantScopedRepository(session, principal, Agent).get_by_id(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail={"code": "AGENT_NOT_FOUND"})
    return agent


@router.get("/me")
async def get_me(
    identity: AdminIdentity = Depends(get_admin_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    user = await session.get(AdminUser, identity.admin_user_id)
    if user is None:
        raise HTTPException(status_code=401, detail={"code": "INVALID_AUTHENTICATION"})
    memberships = await session.execute(
        select(AdminMembership, Organization)
        .join(Organization, Organization.id == AdminMembership.organization_id)
        .where(
            AdminMembership.admin_user_id == user.id,
            AdminMembership.status == "active",
            Organization.status == "active",
        )
        .order_by(Organization.name)
    )
    return {
        "data": {
            "admin_user_id": str(user.id),
            "email": user.email,
            "display_name": user.display_name,
            "memberships": [
                {
                    "organization": OrganizationRead.model_validate(org).model_dump(mode="json"),
                    "role": membership.role,
                }
                for membership, org in memberships.all()
            ],
            # Shown in the console. Signed-in administrators only.
            "gateway_version": __version__,
        }
    }


@router.get("/organizations")
async def list_organizations(
    identity: AdminIdentity = Depends(get_admin_identity),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    rows = await session.scalars(
        select(Organization)
        .join(AdminMembership, AdminMembership.organization_id == Organization.id)
        .where(
            AdminMembership.admin_user_id == identity.admin_user_id,
            AdminMembership.status == "active",
        )
        .order_by(Organization.name)
    )
    return {
        "data": {
            "items": [
                OrganizationRead.model_validate(row).model_dump(mode="json") for row in rows.all()
            ],
            "next_cursor": None,
        }
    }


@router.get("/organizations/{organization_id}")
async def get_organization(
    organization_id: uuid.UUID,
    principal: AdminPrincipal = Depends(get_admin_principal),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    if organization_id != principal.organization_id:
        raise HTTPException(status_code=403, detail={"code": "ORGANIZATION_ACCESS_DENIED"})
    organization = await session.get(Organization, organization_id)
    if organization is None:
        raise HTTPException(status_code=404, detail={"code": "ORGANIZATION_NOT_FOUND"})
    return {"data": OrganizationRead.model_validate(organization).model_dump(mode="json")}


@router.post("/agents", status_code=status.HTTP_201_CREATED)
async def create_agent(
    payload: AgentCreate,
    request: Request,
    response: Response,
    principal: AdminPrincipal = Depends(require_admin_roles("owner", "admin")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    agent = Agent(
        organization_id=principal.organization_id,
        name=payload.name,
        description=payload.description,
        framework=payload.framework,
        runtime_metadata=payload.runtime_metadata,
        owner_admin_membership_id=principal.membership_id,
        status="pending",
    )
    await TenantScopedRepository(session, principal, Agent).add(agent)
    _audit(
        session,
        request,
        principal,
        "agent.registered",
        agent_id=agent.id,
        metadata={"agent_name": agent.name},
    )
    await session.commit()
    await session.refresh(agent)
    response.headers["Cache-Control"] = "no-store"
    return {"data": AgentRead.model_validate(agent).model_dump(mode="json")}


@router.get("/agents")
async def list_agents(
    limit: int = 50,
    principal: AdminPrincipal = Depends(get_admin_principal),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=422, detail={"code": "INVALID_LIMIT"})
    agents = await TenantScopedRepository(session, principal, Agent).list(
        limit=limit, order_by=Agent.created_at.desc()
    )
    return {
        "data": {
            "items": [AgentRead.model_validate(agent).model_dump(mode="json") for agent in agents],
            "next_cursor": None,
        }
    }


@router.get("/agents/{agent_id}")
async def get_agent(
    agent_id: uuid.UUID,
    principal: AdminPrincipal = Depends(get_admin_principal),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    agent = await _get_agent(session, principal, agent_id)
    return {"data": AgentRead.model_validate(agent).model_dump(mode="json")}


@router.patch("/agents/{agent_id}")
async def update_agent(
    agent_id: uuid.UUID,
    payload: AgentUpdate,
    request: Request,
    principal: AdminPrincipal = Depends(require_admin_roles("owner", "admin")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    agent = await _get_agent(session, principal, agent_id)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail={"code": "EMPTY_UPDATE"})
    for key, value in changes.items():
        setattr(agent, key, value)
    _audit(session, request, principal, "agent.updated", agent_id=agent.id)
    await session.commit()
    await session.refresh(agent)
    return {"data": AgentRead.model_validate(agent).model_dump(mode="json")}


@router.post("/agents/{agent_id}/activate")
async def activate_agent(
    agent_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_admin_roles("owner", "admin")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    agent = await _get_agent(session, principal, agent_id)
    if agent.status not in {"pending", "disabled"}:
        raise HTTPException(status_code=409, detail={"code": "INVALID_AGENT_STATE"})
    active_credential = await TenantScopedRepository(session, principal, AgentCredential).first(
        AgentCredential.agent_id == agent.id,
        AgentCredential.status == "active",
        (AgentCredential.expires_at.is_(None) | (AgentCredential.expires_at > datetime.now(UTC))),
    )
    if active_credential is None:
        raise HTTPException(status_code=409, detail={"code": "ACTIVE_CREDENTIAL_REQUIRED"})
    state = await licensing.load_state(session, lock=True)
    limit = licensing.status_of(state).activation_limit
    if limit is not None and await licensing.count_active_agents(session) >= limit:
        raise HTTPException(status_code=409, detail={"code": "AGENT_LIMIT_REACHED", "limit": limit})
    if state is not None and state.trial_started_at is None:
        state.trial_started_at = datetime.now(UTC)
    agent.status = "active"
    agent.activated_at = datetime.now(UTC)
    agent.license_priority_at = None
    agent.disabled_at = None
    _audit(session, request, principal, "agent.activated", agent_id=agent.id)
    await session.commit()
    await session.refresh(agent)
    return {"data": AgentRead.model_validate(agent).model_dump(mode="json")}


@router.post("/agents/{agent_id}/disable")
async def disable_agent(
    agent_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_admin_roles("owner", "admin")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    agent = await _get_agent(session, principal, agent_id)
    if agent.status in {"disabled", "revoked"}:
        raise HTTPException(status_code=409, detail={"code": "INVALID_AGENT_STATE"})
    agent.status = "disabled"
    agent.disabled_at = datetime.now(UTC)
    _audit(session, request, principal, "agent.disabled", agent_id=agent.id)
    await session.commit()
    await session.refresh(agent)
    return {"data": AgentRead.model_validate(agent).model_dump(mode="json")}


@router.post("/agents/{agent_id}/revoke")
async def revoke_agent(
    agent_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_admin_roles("owner")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    agent = await _get_agent(session, principal, agent_id)
    if agent.status == "revoked":
        raise HTTPException(status_code=409, detail={"code": "INVALID_AGENT_STATE"})
    now = datetime.now(UTC)
    agent.status = "revoked"
    agent.revoked_at = now
    credentials = await TenantScopedRepository(session, principal, AgentCredential).list(
        AgentCredential.agent_id == agent.id,
        AgentCredential.status == "active",
        limit=200,
    )
    for credential in credentials:
        credential.status = "revoked"
        credential.revoked_at = now
        credential.revokes_at = None
    _audit(session, request, principal, "agent.revoked", agent_id=agent.id)
    await session.commit()
    await session.refresh(agent)
    return {"data": AgentRead.model_validate(agent).model_dump(mode="json")}


@router.get("/agents/{agent_id}/credentials")
async def list_credentials(
    agent_id: uuid.UUID,
    principal: AdminPrincipal = Depends(require_admin_roles("owner", "admin", "auditor")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _get_agent(session, principal, agent_id)
    credentials = await TenantScopedRepository(session, principal, AgentCredential).list(
        AgentCredential.agent_id == agent_id,
        limit=200,
        order_by=AgentCredential.created_at.desc(),
    )
    return {
        "data": {
            "items": [
                CredentialRead.model_validate(item).model_dump(mode="json") for item in credentials
            ],
            "next_cursor": None,
        }
    }


@router.post("/agents/{agent_id}/credentials", status_code=status.HTTP_201_CREATED)
async def create_credential(
    agent_id: uuid.UUID,
    payload: CredentialIssue,
    request: Request,
    response: Response,
    principal: AdminPrincipal = Depends(require_admin_roles("owner", "admin")),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    agent = await _get_agent(session, principal, agent_id)
    if agent.status in {"disabled", "revoked"}:
        raise HTTPException(status_code=409, detail={"code": "AGENT_NOT_ELIGIBLE_FOR_CREDENTIAL"})
    expires_at = payload.expires_at or datetime.now(UTC) + timedelta(
        days=settings.credential_secret_ttl_days
    )
    if expires_at > datetime.now(UTC) + timedelta(days=settings.credential_secret_ttl_days):
        raise HTTPException(status_code=422, detail={"code": "CREDENTIAL_EXPIRY_EXCEEDS_POLICY"})
    credential, token = await issue_credential(
        session, organization_id=principal.organization_id, agent=agent, expires_at=expires_at
    )
    _audit(
        session,
        request,
        principal,
        "credential.issued",
        agent_id=agent.id,
        credential_id=credential.id,
        metadata={"credential_type": "opaque_secret"},
    )
    await session.commit()
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    return {
        "data": CredentialIssued(
            credential_id=credential.id,
            credential_type="opaque_secret",
            client_id=str(credential.id),
            client_secret=token,
            expires_at=credential.expires_at,
        ).model_dump(mode="json")
    }


@router.post(
    "/agents/{agent_id}/credentials/{credential_id}/rotate", status_code=status.HTTP_201_CREATED
)
async def rotate_credential(
    agent_id: uuid.UUID,
    credential_id: uuid.UUID,
    payload: CredentialRotate,
    request: Request,
    response: Response,
    principal: AdminPrincipal = Depends(require_admin_roles("owner", "admin")),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    agent = await _get_agent(session, principal, agent_id)
    old = await TenantScopedRepository(session, principal, AgentCredential).first(
        AgentCredential.id == credential_id,
        AgentCredential.agent_id == agent_id,
    )
    if old is None:
        raise HTTPException(status_code=404, detail={"code": "CREDENTIAL_NOT_FOUND"})
    now = datetime.now(UTC)
    if (
        old.status != "active"
        or (old.expires_at is not None and old.expires_at <= now)
        or (old.revokes_at is not None and old.revokes_at <= now)
    ):
        raise HTTPException(status_code=409, detail={"code": "CREDENTIAL_NOT_ROTATABLE"})
    if payload.overlap_seconds > settings.credential_rotation_max_overlap_seconds:
        raise HTTPException(status_code=422, detail={"code": "ROTATION_OVERLAP_EXCEEDS_POLICY"})
    expires_at = payload.expires_at or now + timedelta(days=settings.credential_secret_ttl_days)
    if expires_at > now + timedelta(days=settings.credential_secret_ttl_days):
        raise HTTPException(status_code=422, detail={"code": "CREDENTIAL_EXPIRY_EXCEEDS_POLICY"})
    new_credential, token = await issue_credential(
        session, organization_id=principal.organization_id, agent=agent, expires_at=expires_at
    )
    if payload.overlap_seconds == 0:
        old.status = "revoked"
        old.revoked_at = now
    else:
        old.revokes_at = now + timedelta(seconds=payload.overlap_seconds)
    _audit(
        session,
        request,
        principal,
        "credential.rotated",
        agent_id=agent.id,
        credential_id=old.id,
        metadata={
            "credential_id": str(new_credential.id),
            "overlap_seconds": payload.overlap_seconds,
        },
    )
    await session.commit()
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    return {
        "data": CredentialIssued(
            credential_id=new_credential.id,
            credential_type="opaque_secret",
            client_id=str(new_credential.id),
            client_secret=token,
            expires_at=new_credential.expires_at,
        ).model_dump(mode="json")
    }


@router.post("/agents/{agent_id}/credentials/{credential_id}/revoke")
async def revoke_credential(
    agent_id: uuid.UUID,
    credential_id: uuid.UUID,
    request: Request,
    principal: AdminPrincipal = Depends(require_admin_roles("owner", "admin")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    await _get_agent(session, principal, agent_id)
    credential = await TenantScopedRepository(session, principal, AgentCredential).first(
        AgentCredential.id == credential_id,
        AgentCredential.agent_id == agent_id,
    )
    if credential is None:
        raise HTTPException(status_code=404, detail={"code": "CREDENTIAL_NOT_FOUND"})
    if credential.status != "active":
        raise HTTPException(status_code=409, detail={"code": "CREDENTIAL_NOT_ACTIVE"})
    credential.status = "revoked"
    credential.revoked_at = datetime.now(UTC)
    credential.revokes_at = None
    _audit(
        session,
        request,
        principal,
        "credential.revoked",
        agent_id=agent_id,
        credential_id=credential.id,
    )
    await session.commit()
    await session.refresh(credential)
    return {"data": CredentialRead.model_validate(credential).model_dump(mode="json")}
