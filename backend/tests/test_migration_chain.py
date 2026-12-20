from __future__ import annotations

import ast
from pathlib import Path
from typing import Any


def _get_assignment_value(source: str, variable_name: str) -> Any:
    """Extract a top-level literal assignment from a Python migration."""
    module = ast.parse(source)

    for node in module.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == variable_name:
                    return ast.literal_eval(node.value)

        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == variable_name:
                return ast.literal_eval(node.value)

    raise AssertionError(f"Missing assignment for {variable_name!r}")


def test_phase_one_migration_chain_is_complete_and_ordered() -> None:
    versions = Path(__file__).parents[1] / "app" / "database" / "migrations" / "versions"

    expected = [
        "0001_core_tenants.py",
        "0002_agent_identity.py",
        "0003_authorization.py",
        "0004_tool_registry.py",
        "0005_policies.py",
        "0006_audit.py",
        "0007_credential_rotation.py",
        "0008_invocation_outcomes_and_active_versions.py",
        "0009_tool_governance.py",
        "0010_upstream_credentials.py",
        "0011_local_admin_login.py",
        "0012_license_state.py",
    ]

    actual = sorted(path.name for path in versions.glob("*.py"))
    assert actual == expected

    expected_links = {
        "0001_core_tenants.py": ("0001_core_tenants", None),
        "0002_agent_identity.py": (
            "0002_agent_identity",
            "0001_core_tenants",
        ),
        "0003_authorization.py": (
            "0003_authorization",
            "0002_agent_identity",
        ),
        "0004_tool_registry.py": (
            "0004_tool_registry",
            "0003_authorization",
        ),
        "0005_policies.py": (
            "0005_policies",
            "0004_tool_registry",
        ),
        "0006_audit.py": (
            "0006_audit",
            "0005_policies",
        ),
        "0007_credential_rotation.py": (
            "0007_credential_rotation",
            "0006_audit",
        ),
        "0008_invocation_outcomes_and_active_versions.py": (
            "0008_invocation_outcomes",
            "0007_credential_rotation",
        ),
        "0009_tool_governance.py": (
            "0009_tool_governance",
            "0008_invocation_outcomes",
        ),
        "0010_upstream_credentials.py": (
            "0010_upstream_credentials",
            "0009_tool_governance",
        ),
        "0011_local_admin_login.py": (
            "0011_local_admin_login",
            "0010_upstream_credentials",
        ),
        "0012_license_state.py": (
            "0012_license_state",
            "0011_local_admin_login",
        ),
    }

    for filename, (expected_revision, expected_down_revision) in expected_links.items():
        source = (versions / filename).read_text(encoding="utf-8")

        assert _get_assignment_value(source, "revision") == expected_revision
        assert _get_assignment_value(source, "down_revision") == expected_down_revision
