"""SQLAlchemy models for the ZEVYX schema.

The PostgreSQL database is authoritative for tenant identity, authorization
configuration, approved tool metadata, policy versions, and audit metadata.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, cast

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, MappedColumn, mapped_column
from sqlalchemy.types import JSON, Uuid

from app.database.base import Base

JSON_DOCUMENT = JSON().with_variant(JSONB(), "postgresql")


def uuid_pk() -> MappedColumn[uuid.UUID]:
    return cast(
        MappedColumn[uuid.UUID],
        mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4),
    )


def created_at_column() -> MappedColumn[datetime]:
    return cast(
        MappedColumn[datetime],
        mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )


def updated_at_column() -> MappedColumn[datetime]:
    return cast(
        MappedColumn[datetime],
        mapped_column(
            DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
        ),
    )


class Organization(Base):
    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'suspended')", name="ck_organizations_status"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'active'"))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()


class AdminUser(Base):
    __tablename__ = "admin_users"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'disabled')", name="ck_admin_users_status"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    external_subject: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    email: Mapped[str | None] = mapped_column(String(320))
    display_name: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'active'"))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()


class AdminLocalCredential(Base):
    """Password of a built-in administrator (``ADMIN_LOGIN=local``, ADR 0013)."""

    __tablename__ = "admin_local_credentials"
    __table_args__ = (
        CheckConstraint("failed_attempts >= 0", name="ck_admin_local_credentials_attempts"),
    )

    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("admin_users.id", name="fk_admin_local_credentials_user"),
        primary_key=True,
    )
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    # Set while the password is temporary: it expires then, and must be changed.
    temporary_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()


class AdminSession(Base):
    """A built-in administrator's session; only the token's digest is stored."""

    __tablename__ = "admin_sessions"
    __table_args__ = (
        UniqueConstraint("token_digest", name="uq_admin_sessions_token_digest"),
        Index("ix_admin_sessions_user", "admin_user_id"),
        Index("ix_admin_sessions_expiry", "expires_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("admin_users.id", name="fk_admin_sessions_user"),
        nullable=False,
    )
    token_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AdminMembership(Base):
    __tablename__ = "admin_memberships"
    __table_args__ = (
        CheckConstraint(
            "role IN ('owner', 'admin', 'operator', 'auditor')", name="ck_admin_memberships_role"
        ),
        CheckConstraint("status IN ('active', 'disabled')", name="ck_admin_memberships_status"),
        UniqueConstraint("organization_id", "admin_user_id", name="uq_admin_memberships_org_user"),
        UniqueConstraint("id", "organization_id", name="uq_admin_memberships_id_org"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", name="fk_admin_memberships_organization"),
        nullable=False,
    )
    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("admin_users.id", name="fk_admin_memberships_admin_user"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'active'"))
    created_at: Mapped[datetime] = created_at_column()


class Agent(Base):
    __tablename__ = "agents"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'active', 'disabled', 'revoked')", name="ck_agents_status"
        ),
        UniqueConstraint("id", "organization_id", name="uq_agents_id_org"),
        ForeignKeyConstraint(
            ["owner_admin_membership_id", "organization_id"],
            ["admin_memberships.id", "admin_memberships.organization_id"],
            name="fk_agents_owner_membership_org",
        ),
        Index("ix_agents_org_status", "organization_id", "status"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", name="fk_agents_organization"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    owner_admin_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'pending'")
    )
    framework: Mapped[str | None] = mapped_column(String(100))
    runtime_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSON_DOCUMENT, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set when an owner chooses this agent to keep running above the plan's limit.
    license_priority_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LicenseState(Base):
    """The installation's license key and trial start: exactly one row (ADR 0017)."""

    __tablename__ = "license_state"
    __table_args__ = (CheckConstraint("id = 1", name="ck_license_state_single_row"),)

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    trial_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    license_key: Mapped[str | None] = mapped_column(Text)
    license_installed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentCredential(Base):
    __tablename__ = "agent_credentials"
    __table_args__ = (
        CheckConstraint(
            "credential_type IN ('opaque_secret', 'public_key', 'external_subject')",
            name="ck_agent_credentials_type",
        ),
        CheckConstraint(
            "status IN ('active', 'revoked', 'expired')", name="ck_agent_credentials_status"
        ),
        CheckConstraint(
            "(credential_type = 'opaque_secret' AND secret_hash IS NOT NULL "
            "AND public_key_pem IS NULL AND external_issuer IS NULL AND external_subject IS NULL) "
            "OR (credential_type = 'public_key' AND public_key_pem IS NOT NULL "
            "AND secret_hash IS NULL AND external_issuer IS NULL AND external_subject IS NULL) "
            "OR (credential_type = 'external_subject' AND external_issuer IS NOT NULL "
            "AND external_subject IS NOT NULL AND secret_hash IS NULL AND public_key_pem IS NULL)",
            name="ck_agent_credentials_material_by_type",
        ),
        UniqueConstraint(
            "organization_id", "credential_fingerprint", name="uq_agent_credentials_org_fingerprint"
        ),
        UniqueConstraint(
            "id", "organization_id", "agent_id", name="uq_agent_credentials_id_org_agent"
        ),
        ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agents.id", "agents.organization_id"],
            name="fk_agent_credentials_agent_org",
        ),
        Index("ix_agent_credentials_agent_status", "organization_id", "agent_id", "status"),
        Index(
            "ix_agent_credentials_revokes_at",
            "status",
            "revokes_at",
            postgresql_where=text("revokes_at IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    agent_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    credential_type: Mapped[str] = mapped_column(String(30), nullable=False)
    credential_fingerprint: Mapped[str] = mapped_column(String(255), nullable=False)
    secret_hash: Mapped[str | None] = mapped_column(Text)
    public_key_pem: Mapped[str | None] = mapped_column(Text)
    external_issuer: Mapped[str | None] = mapped_column(String(255))
    external_subject: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'active'"))
    created_at: Mapped[datetime] = created_at_column()
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revokes_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Permission(Base):
    __tablename__ = "permissions"

    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created_at_column()


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_roles_org_name"),
        UniqueConstraint("id", "organization_id", name="uq_roles_id_org"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", name="fk_roles_organization"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()


class RolePermission(Base):
    __tablename__ = "role_permissions"
    __table_args__ = (
        CheckConstraint("effect IN ('allow', 'deny')", name="ck_role_permissions_effect"),
        UniqueConstraint(
            "role_id", "permission_id", "effect", name="uq_role_permissions_role_perm_effect"
        ),
        ForeignKeyConstraint(
            ["role_id", "organization_id"],
            ["roles.id", "roles.organization_id"],
            name="fk_role_permissions_role_org",
        ),
        Index("ix_role_permissions_role", "organization_id", "role_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    role_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    permission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("permissions.id", name="fk_role_permissions_permission"),
        nullable=False,
    )
    effect: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'allow'"))
    created_at: Mapped[datetime] = created_at_column()


class AgentRoleAssignment(Base):
    __tablename__ = "agent_role_assignments"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "agent_id",
            "role_id",
            name="uq_agent_role_assignments_org_agent_role",
        ),
        ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agents.id", "agents.organization_id"],
            name="fk_agent_role_assignments_agent_org",
        ),
        ForeignKeyConstraint(
            ["role_id", "organization_id"],
            ["roles.id", "roles.organization_id"],
            name="fk_agent_role_assignments_role_org",
        ),
        ForeignKeyConstraint(
            ["assigned_by_admin_membership_id", "organization_id"],
            ["admin_memberships.id", "admin_memberships.organization_id"],
            name="fk_agent_role_assignments_assigner_org",
        ),
        Index("ix_agent_role_assignments_agent", "organization_id", "agent_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    agent_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    role_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    assigned_by_admin_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    created_at: Mapped[datetime] = created_at_column()
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentPermissionGrant(Base):
    __tablename__ = "agent_permission_grants"
    __table_args__ = (
        CheckConstraint("effect IN ('allow', 'deny')", name="ck_agent_permission_grants_effect"),
        CheckConstraint(
            "COALESCE(resource_scope->>'mode', '') IN ('allowlist', 'namespace')",
            name="ck_agent_permission_grants_scope_mode",
        ),
        CheckConstraint(
            "(resource_scope->>'mode' <> 'allowlist' OR "
            "COALESCE(jsonb_typeof(resource_scope->'resource_ids'), '') = 'array') "
            "AND (resource_scope->>'mode' <> 'namespace' OR "
            "(COALESCE(jsonb_typeof(resource_scope->'namespace'), '') = 'string' "
            "AND length(resource_scope->>'namespace') > 0 "
            "AND position('*' in resource_scope->>'namespace') = 0))",
            name="ck_agent_permission_grants_scope_shape",
        ),
        ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agents.id", "agents.organization_id"],
            name="fk_agent_permission_grants_agent_org",
        ),
        ForeignKeyConstraint(
            ["granted_by_admin_membership_id", "organization_id"],
            ["admin_memberships.id", "admin_memberships.organization_id"],
            name="fk_agent_permission_grants_grantor_org",
        ),
        Index("ix_agent_permission_grants_agent", "organization_id", "agent_id", "permission_id"),
        Index("ix_agent_permission_grants_scope", "resource_scope", postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    agent_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    permission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("permissions.id", name="fk_agent_permission_grants_permission"),
        nullable=False,
    )
    effect: Mapped[str] = mapped_column(String(10), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(100), nullable=False)
    resource_scope: Mapped[dict[str, Any]] = mapped_column(JSON_DOCUMENT, nullable=False)
    granted_by_admin_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    created_at: Mapped[datetime] = created_at_column()
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UpstreamServer(Base):
    __tablename__ = "upstream_servers"
    __table_args__ = (
        CheckConstraint(
            "transport IN ('streamable_http', 'stdio')", name="ck_upstream_servers_transport"
        ),
        CheckConstraint(
            "status IN ('active', 'disabled', 'revoked')", name="ck_upstream_servers_status"
        ),
        CheckConstraint(
            "(transport = 'streamable_http' AND endpoint_url IS NOT NULL AND command_reference IS NULL) "
            "OR (transport = 'stdio' AND command_reference IS NOT NULL AND endpoint_url IS NULL)",
            name="ck_upstream_servers_transport_config",
        ),
        CheckConstraint(
            "transport <> 'stdio' OR status = 'disabled'",
            name="ck_upstream_servers_stdio_disabled_in_phase1",
        ),
        UniqueConstraint("organization_id", "name", name="uq_upstream_servers_org_name"),
        UniqueConstraint("id", "organization_id", name="uq_upstream_servers_id_org"),
        Index("ix_upstream_servers_org_status", "organization_id", "status"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", name="fk_upstream_servers_organization"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    transport: Mapped[str] = mapped_column(String(30), nullable=False)
    endpoint_url: Mapped[str | None] = mapped_column(Text)
    command_reference: Mapped[str | None] = mapped_column(Text)
    credential_secret_ref: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'disabled'")
    )
    configuration: Mapped[dict[str, Any]] = mapped_column(
        JSON_DOCUMENT, nullable=False, server_default=text("'{}'::jsonb")
    )
    # Optimistic concurrency for control-plane updates (ETag / If-Match).
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()


class UpstreamCredential(Base):
    """A binding from an upstream to a secret *reference* (ADR 0011).

    The secret itself lives in the configured secret provider. A binding is
    tied to the exact destination origin the upstream had when it was bound;
    it is immutable apart from revocation (trigger enforced).
    """

    __tablename__ = "upstream_credentials"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('bearer', 'header', 'oauth2_client_credentials')",
            name="ck_upstream_credentials_kind",
        ),
        CheckConstraint("status IN ('active', 'revoked')", name="ck_upstream_credentials_status"),
        CheckConstraint(
            "(kind <> 'header' OR header_name IS NOT NULL) "
            "AND (kind <> 'oauth2_client_credentials' "
            "OR (oauth_token_url IS NOT NULL AND oauth_client_id IS NOT NULL "
            "AND oauth_client_auth IN ('client_secret_basic', 'client_secret_post')))",
            name="ck_upstream_credentials_shape",
        ),
        CheckConstraint(
            "(status = 'revoked') = (revoked_at IS NOT NULL)",
            name="ck_upstream_credentials_revocation",
        ),
        UniqueConstraint("id", "organization_id", name="uq_upstream_credentials_id_org"),
        ForeignKeyConstraint(
            ["upstream_server_id", "organization_id"],
            ["upstream_servers.id", "upstream_servers.organization_id"],
            name="fk_upstream_credentials_upstream_org",
        ),
        ForeignKeyConstraint(
            ["rotated_from_id", "organization_id"],
            ["upstream_credentials.id", "upstream_credentials.organization_id"],
            name="fk_upstream_credentials_rotated_from_org",
        ),
        ForeignKeyConstraint(
            ["created_by_admin_membership_id", "organization_id"],
            ["admin_memberships.id", "admin_memberships.organization_id"],
            name="fk_upstream_credentials_creator_org",
        ),
        Index(
            "uq_upstream_credentials_one_active",
            "organization_id",
            "upstream_server_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    upstream_server_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    secret_ref: Mapped[str] = mapped_column(Text, nullable=False)
    header_name: Mapped[str | None] = mapped_column(String(100))
    oauth_token_url: Mapped[str | None] = mapped_column(Text)
    oauth_client_id: Mapped[str | None] = mapped_column(String(255))
    oauth_scope: Mapped[str | None] = mapped_column(String(1000))
    oauth_resource: Mapped[str | None] = mapped_column(Text)
    oauth_client_auth: Mapped[str | None] = mapped_column(String(30))
    destination: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'active'"))
    rotated_from_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    created_by_admin_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    created_at: Mapped[datetime] = created_at_column()
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[str | None] = mapped_column(String(100))


class Tool(Base):
    __tablename__ = "tools"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'disabled')", name="ck_tools_status"),
        CheckConstraint(
            "risk_class IN ('low', 'standard', 'high', 'critical')", name="ck_tools_risk_class"
        ),
        CheckConstraint("timeout_ms BETWEEN 100 AND 120000", name="ck_tools_timeout_ms"),
        CheckConstraint(
            "status <> 'active' OR active_version_id IS NOT NULL",
            name="ck_tools_active_requires_version",
        ),
        ForeignKeyConstraint(
            ["upstream_server_id", "organization_id"],
            ["upstream_servers.id", "upstream_servers.organization_id"],
            name="fk_tools_upstream_org",
        ),
        ForeignKeyConstraint(
            ["active_version_id", "id", "organization_id"],
            ["tool_versions.id", "tool_versions.tool_id", "tool_versions.organization_id"],
            name="fk_tools_active_version",
            use_alter=True,
        ),
        UniqueConstraint("organization_id", "public_name", name="uq_tools_org_public_name"),
        UniqueConstraint("id", "organization_id", name="uq_tools_id_org"),
        Index("ix_tools_org_status", "organization_id", "status"),
        Index("ix_tools_upstream", "organization_id", "upstream_server_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    upstream_server_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    public_name: Mapped[str] = mapped_column(String(200), nullable=False)
    upstream_name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    input_schema: Mapped[dict[str, Any]] = mapped_column(JSON_DOCUMENT, nullable=False)
    output_schema: Mapped[dict[str, Any] | None] = mapped_column(JSON_DOCUMENT)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'disabled'")
    )
    risk_class: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'standard'")
    )
    timeout_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("15000"))
    configuration: Mapped[dict[str, Any]] = mapped_column(
        JSON_DOCUMENT, nullable=False, server_default=text("'{}'::jsonb")
    )
    # The single explicit active version (ADR 0009). Execution and discovery
    # use only this version's schemas and configuration.
    active_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()


TOOL_VERSION_STATES = ("proposed", "approved", "active", "deprecated", "quarantined", "revoked")


class ToolProposal(Base):
    """An untrusted upstream tool definition observed by discovery (ADR 0010)."""

    __tablename__ = "tool_proposals"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected')", name="ck_tool_proposals_status"
        ),
        CheckConstraint("definition_digest ~ '^[0-9a-f]{64}$'", name="ck_tool_proposals_digest"),
        UniqueConstraint("id", "organization_id", name="uq_tool_proposals_id_org"),
        UniqueConstraint(
            "organization_id",
            "upstream_server_id",
            "upstream_name",
            "definition_digest",
            name="uq_tool_proposals_definition",
        ),
        ForeignKeyConstraint(
            ["upstream_server_id", "organization_id"],
            ["upstream_servers.id", "upstream_servers.organization_id"],
            name="fk_tool_proposals_upstream_org",
        ),
        ForeignKeyConstraint(
            ["previous_proposal_id", "organization_id"],
            ["tool_proposals.id", "tool_proposals.organization_id"],
            name="fk_tool_proposals_previous_org",
        ),
        ForeignKeyConstraint(
            ["discovered_by_admin_membership_id", "organization_id"],
            ["admin_memberships.id", "admin_memberships.organization_id"],
            name="fk_tool_proposals_discoverer_org",
        ),
        ForeignKeyConstraint(
            ["decided_by_admin_membership_id", "organization_id"],
            ["admin_memberships.id", "admin_memberships.organization_id"],
            name="fk_tool_proposals_decider_org",
        ),
        Index(
            "ix_tool_proposals_latest",
            "organization_id",
            "upstream_server_id",
            "upstream_name",
            text("last_seen_at DESC"),
        ),
        Index("ix_tool_proposals_status", "organization_id", "status"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    upstream_server_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    upstream_name: Mapped[str] = mapped_column(String(200), nullable=False)
    definition: Mapped[dict[str, Any]] = mapped_column(JSON_DOCUMENT, nullable=False)
    definition_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'pending'")
    )
    flags: Mapped[list[Any]] = mapped_column(
        JSON_DOCUMENT, nullable=False, server_default=text("'[]'::jsonb")
    )
    previous_proposal_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    discovered_by_admin_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    decided_by_admin_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_reason: Mapped[str | None] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ToolVersion(Base):
    __tablename__ = "tool_versions"
    __table_args__ = (
        CheckConstraint("version_number > 0", name="ck_tool_versions_version_number"),
        CheckConstraint(
            "state IN ('proposed', 'approved', 'active', 'deprecated', 'quarantined', 'revoked')",
            name="ck_tool_versions_state",
        ),
        CheckConstraint(
            "definition_digest IS NULL OR definition_digest ~ '^[0-9a-f]{64}$'",
            name="ck_tool_versions_digest",
        ),
        ForeignKeyConstraint(
            ["proposal_id", "organization_id"],
            ["tool_proposals.id", "tool_proposals.organization_id"],
            name="fk_tool_versions_proposal_org",
        ),
        ForeignKeyConstraint(
            ["approved_by_admin_membership_id", "organization_id"],
            ["admin_memberships.id", "admin_memberships.organization_id"],
            name="fk_tool_versions_approver_org",
        ),
        Index(
            "uq_tool_versions_one_active",
            "organization_id",
            "tool_id",
            unique=True,
            postgresql_where=text("state = 'active'"),
        ),
        ForeignKeyConstraint(
            ["tool_id", "organization_id"],
            ["tools.id", "tools.organization_id"],
            name="fk_tool_versions_tool_org",
        ),
        ForeignKeyConstraint(
            ["created_by_admin_membership_id", "organization_id"],
            ["admin_memberships.id", "admin_memberships.organization_id"],
            name="fk_tool_versions_creator_org",
        ),
        UniqueConstraint(
            "organization_id", "tool_id", "version_number", name="uq_tool_versions_org_tool_version"
        ),
        UniqueConstraint("id", "organization_id", name="uq_tool_versions_id_org"),
        UniqueConstraint("id", "tool_id", "organization_id", name="uq_tool_versions_id_tool_org"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    tool_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    input_schema: Mapped[dict[str, Any]] = mapped_column(JSON_DOCUMENT, nullable=False)
    output_schema: Mapped[dict[str, Any] | None] = mapped_column(JSON_DOCUMENT)
    configuration: Mapped[dict[str, Any]] = mapped_column(
        JSON_DOCUMENT, nullable=False, server_default=text("'{}'::jsonb")
    )
    change_summary: Mapped[str | None] = mapped_column(Text)
    created_by_admin_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    created_at: Mapped[datetime] = created_at_column()
    # Lifecycle (mutable only along allowed transitions; DB trigger enforced).
    state: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'proposed'")
    )
    # Pinned upstream definition (immutable).
    description: Mapped[str | None] = mapped_column(Text)
    annotations: Mapped[dict[str, Any] | None] = mapped_column(JSON_DOCUMENT)
    definition_digest: Mapped[str | None] = mapped_column(String(64))
    proposal_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    approved_by_admin_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state_reason: Mapped[str | None] = mapped_column(String(100))


class ToolPermissionRequirement(Base):
    __tablename__ = "tool_permission_requirements"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tool_id", "organization_id"],
            ["tools.id", "tools.organization_id"],
            name="fk_tool_permission_requirements_tool_org",
        ),
        UniqueConstraint(
            "organization_id",
            "tool_id",
            "operation",
            name="uq_tool_permission_requirements_org_tool_operation",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    tool_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    operation: Mapped[str] = mapped_column(String(100), nullable=False)
    permission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("permissions.id", name="fk_tool_permission_requirements_permission"),
        nullable=False,
    )
    resource_type: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = created_at_column()


class Policy(Base):
    __tablename__ = "policies"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'active', 'disabled', 'retired')", name="ck_policies_status"
        ),
        CheckConstraint("effect IN ('allow', 'deny')", name="ck_policies_effect"),
        CheckConstraint("version_number > 0", name="ck_policies_version_number"),
        ForeignKeyConstraint(
            ["created_by_admin_membership_id", "organization_id"],
            ["admin_memberships.id", "admin_memberships.organization_id"],
            name="fk_policies_creator_org",
        ),
        UniqueConstraint(
            "organization_id", "name", "version_number", name="uq_policies_org_name_version"
        ),
        UniqueConstraint("id", "organization_id", name="uq_policies_id_org"),
        Index("ix_policies_org_status_priority", "organization_id", "status", "priority"),
        Index(
            "uq_policies_one_active_version_per_name",
            "organization_id",
            "name",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", name="fk_policies_organization"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'draft'"))
    effect: Mapped[str] = mapped_column(String(10), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("100"))
    policy_definition: Mapped[dict[str, Any]] = mapped_column(JSON_DOCUMENT, nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    created_by_admin_membership_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint(
            "actor_type IN ('agent', 'admin', 'system', 'anonymous')",
            name="ck_audit_events_actor_type",
        ),
        CheckConstraint(
            "outcome IN ('success', 'denied', 'failure', 'error', 'unknown')",
            name="ck_audit_events_outcome",
        ),
        CheckConstraint(
            "(actor_type <> 'agent' OR (organization_id IS NOT NULL AND agent_id IS NOT NULL)) "
            "AND (agent_id IS NULL OR organization_id IS NOT NULL) "
            "AND (credential_id IS NULL OR (organization_id IS NOT NULL AND agent_id IS NOT NULL)) "
            "AND (tool_id IS NULL OR organization_id IS NOT NULL) "
            "AND (tool_version_id IS NULL OR organization_id IS NOT NULL) "
            "AND (policy_id IS NULL OR organization_id IS NOT NULL)",
            name="ck_audit_events_reference_context",
        ),
        ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agents.id", "agents.organization_id"],
            name="fk_audit_events_agent_org",
        ),
        ForeignKeyConstraint(
            ["credential_id", "organization_id", "agent_id"],
            [
                "agent_credentials.id",
                "agent_credentials.organization_id",
                "agent_credentials.agent_id",
            ],
            name="fk_audit_events_credential_org_agent",
        ),
        ForeignKeyConstraint(
            ["tool_id", "organization_id"],
            ["tools.id", "tools.organization_id"],
            name="fk_audit_events_tool_org",
        ),
        ForeignKeyConstraint(
            ["tool_version_id", "organization_id"],
            ["tool_versions.id", "tool_versions.organization_id"],
            name="fk_audit_events_tool_version_org",
        ),
        ForeignKeyConstraint(
            ["policy_id", "organization_id"],
            ["policies.id", "policies.organization_id"],
            name="fk_audit_events_policy_org",
        ),
        Index("ix_audit_org_time", "organization_id", text("occurred_at DESC")),
        Index("ix_audit_agent_time", "organization_id", "agent_id", text("occurred_at DESC")),
        Index("ix_audit_correlation", "correlation_id"),
        Index("ix_audit_event_type_time", "event_type", "occurred_at"),
        Index(
            "ix_audit_tool_dispatch_time",
            "occurred_at",
            postgresql_where=text("event_type = 'tool.dispatch'"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", name="fk_audit_events_organization")
    )
    actor_type: Mapped[str] = mapped_column(String(30), nullable=False)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    credential_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(100))
    tool_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    tool_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    policy_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    policy_version: Mapped[int | None] = mapped_column(Integer)
    correlation_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(255))
    resource_type: Mapped[str | None] = mapped_column(String(100))
    resource_reference_hash: Mapped[str | None] = mapped_column(String(128))
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON_DOCUMENT, nullable=False, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
