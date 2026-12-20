from __future__ import annotations

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.database.base import Base


def test_phase_one_schema_registers_all_required_tables() -> None:
    expected = {
        "organizations",
        "admin_users",
        "admin_local_credentials",
        "admin_memberships",
        "admin_sessions",
        "agents",
        "agent_credentials",
        "permissions",
        "roles",
        "role_permissions",
        "agent_role_assignments",
        "agent_permission_grants",
        "upstream_servers",
        "upstream_credentials",
        "tools",
        "tool_versions",
        "tool_proposals",
        "tool_permission_requirements",
        "policies",
        "audit_events",
        "license_state",
    }
    assert set(Base.metadata.tables) == expected


def test_tenant_owned_relationships_use_composite_foreign_keys() -> None:
    expected_composites = {
        "agents": {("owner_admin_membership_id", "organization_id")},
        "agent_credentials": {("agent_id", "organization_id")},
        "agent_role_assignments": {
            ("agent_id", "organization_id"),
            ("role_id", "organization_id"),
            ("assigned_by_admin_membership_id", "organization_id"),
        },
        "tools": {("upstream_server_id", "organization_id")},
        "tool_versions": {("tool_id", "organization_id")},
    }

    for table_name, expected_column_sets in expected_composites.items():
        table = Base.metadata.tables[table_name]
        actual = {
            tuple(element.parent.name for element in constraint.elements)
            for constraint in table.foreign_key_constraints
            if len(constraint.elements) > 1
        }
        assert expected_column_sets <= actual


def test_credentials_do_not_define_a_plaintext_secret_column() -> None:
    columns = set(Base.metadata.tables["agent_credentials"].columns.keys())
    assert "secret_hash" in columns
    assert "credential_fingerprint" in columns
    assert "secret" not in columns
    assert "raw_secret" not in columns
    assert "revokes_at" in columns


def test_resource_scope_schema_is_postgresql_jsonb() -> None:
    table = Base.metadata.tables["agent_permission_grants"]
    ddl = str(CreateTable(table).compile(dialect=postgresql.dialect()))
    assert "resource_scope JSONB NOT NULL" in ddl
    assert "ck_agent_permission_grants_scope_mode" in ddl


def test_audit_events_are_append_only_in_migration() -> None:
    from pathlib import Path

    migration = (
        Path(__file__).parents[1] / "app" / "database" / "migrations" / "versions" / "0006_audit.py"
    ).read_text(encoding="utf-8")
    assert "BEFORE UPDATE OR DELETE ON audit_events" in migration
    assert "BEFORE TRUNCATE ON audit_events" in migration
    assert "REVOKE UPDATE, DELETE, TRUNCATE ON TABLE audit_events FROM PUBLIC" in migration


def test_no_optional_tool_invocations_table_is_created() -> None:
    assert "tool_invocations" not in Base.metadata.tables


def test_all_tables_compile_for_postgresql() -> None:
    from sqlalchemy.schema import CreateIndex, CreateTable

    for table in Base.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=postgresql.dialect()))
        assert f"CREATE TABLE {table.name}" in ddl
        for index in table.indexes:
            index_ddl = str(CreateIndex(index).compile(dialect=postgresql.dialect()))
            assert index.name in index_ddl
