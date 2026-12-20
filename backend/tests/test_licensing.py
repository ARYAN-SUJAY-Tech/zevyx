"""The agent limit end to end: real gateway, MCP client and PostgreSQL (ADR 0017).

Opt-in: set ASG_TEST_DATABASE_URL to a dedicated disposable database.
"""

from __future__ import annotations

import asyncio
import csv
import io
import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from conftest import license_key
from sqlalchemy import text
from test_control_plane import apply_migrations, env, events, ok, onboard  # noqa: F401
from test_mcp_interoperability import PROJECT_ROOT, TEST_DATABASE_URL, mcp_client, set_license

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="set ASG_TEST_DATABASE_URL to a dedicated PostgreSQL test database",
)


def ago(days: float) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


@pytest.fixture
async def alone(env):  # noqa: F811
    """This test's agents and organizations are the only active ones."""
    async with env.sessions() as session:
        await session.execute(text("UPDATE agents SET status = 'disabled' WHERE status = 'active'"))
        await session.execute(text("UPDATE organizations SET status = 'suspended'"))
        await session.commit()
    yield env
    await set_license(license_key())


async def add_agent(env, owner, name: str = "extra"):  # noqa: F811
    agent = ok(await env.call(owner, "POST", "/api/v1/agents", json={"name": name}), 201)
    ok(await env.call(owner, "POST", f"/api/v1/agents/{agent['id']}/credentials", json={}), 201)
    return agent["id"], await env.call(owner, "POST", f"/api/v1/agents/{agent['id']}/activate")


async def call_invoice(env, o):  # noqa: F811
    async with mcp_client(env.mcp_url, o.agent_token) as client:
        tools = (await client.list_tools()).tools
        name = ok(await env.call(o.owner, "GET", f"/api/v1/tools/{o.tool_id}"))["public_name"]
        return [tool.name for tool in tools], await client.call_tool(name, {"invoice_id": "inv-1"})


async def test_paused_agent_is_refused_audited_and_restored_by_a_license(alone):
    env = alone  # noqa: F811
    o = await onboard(env)
    others = [await add_agent(env, o.owner, f"extra-{n}") for n in range(3)]
    assert all(response.status_code == 200 for _, response in others)
    # The invoice agent was activated first, so it keeps running: move it last.
    for agent_id, _ in others:
        ok(await env.call(o.owner, "POST", f"/api/v1/agents/{agent_id}/keep-running"))

    await set_license(None, ago(35))  # notice: everything still runs
    visible, result = await call_invoice(env, o)
    assert visible and not result.is_error
    state = ok(await env.call(o.owner, "GET", "/api/v1/license"))
    assert state["mode"] == "notice" and state["paused_agents"] == [] and state["pauses_at"]

    await set_license(None, ago(45))
    calls = env.upstream.calls
    visible, result = await call_invoice(env, o)
    assert visible == [] and result.is_error
    assert env.upstream.calls == calls
    denied = (await events(env, o.owner.organization_id, "authorization.decision"))[-1]
    assert (denied.outcome, denied.reason_code) == ("denied", "AGENT_PAUSED_BY_LICENSE")
    state = ok(await env.call(o.owner, "GET", "/api/v1/license"))
    assert state["mode"] == "personal" and state["agent_limit"] == 3
    assert [agent["id"] for agent in state["paused_agents"]] == [o.agent_id]
    dry_run = ok(
        await env.call(
            o.operator,
            "POST",
            f"/api/v1/tools/{o.tool_id}/dry-run",
            json={"agent_id": o.agent_id, "arguments": {"invoice_id": "inv-1"}},
        )
    )
    assert dry_run["allowed"] and dry_run["agent_paused"] and not dry_run["would_dispatch"]

    # The owner may choose which agents run...
    ok(await env.call(o.owner, "POST", f"/api/v1/agents/{o.agent_id}/keep-running"))
    assert not (await call_invoice(env, o))[1].is_error
    ok(await env.call(o.owner, "POST", f"/api/v1/agents/{others[0][0]}/keep-running"))
    ok(await env.call(o.owner, "POST", f"/api/v1/agents/{others[1][0]}/keep-running"))
    ok(await env.call(o.owner, "POST", f"/api/v1/agents/{others[2][0]}/keep-running"))
    assert (await call_invoice(env, o))[1].is_error

    # ...and a license starts all of them again at once.
    key = license_key(agents=10, plan="starter", sub="Acme")
    state = ok(await env.call(o.owner, "PUT", "/api/v1/license", json={"key": key}))
    assert (state["mode"], state["customer"], state["paused_agents"]) == ("licensed", "Acme", [])
    assert state["installation_active_agents"] == 4
    assert not (await call_invoice(env, o))[1].is_error
    (installed,) = await events(env, o.owner.organization_id, "license.installed")
    assert installed.metadata_json["customer"] == "Acme" and key not in str(installed.metadata_json)


async def test_activation_stops_at_the_limit_even_when_two_arrive_at_once(alone):
    env = alone  # noqa: F811
    owner = await env.admin(await env.organization(), "owner")
    await set_license(license_key(agents=2))
    assert (await add_agent(env, owner))[1].status_code == 200
    waiting = []
    for _ in range(4):
        agent = ok(await env.call(owner, "POST", "/api/v1/agents", json={"name": "race"}), 201)
        path = f"/api/v1/agents/{agent['id']}"
        ok(await env.call(owner, "POST", f"{path}/credentials", json={}), 201)
        waiting.append(env.call(owner, "POST", f"{path}/activate"))
    responses = await asyncio.gather(*waiting)
    assert sorted(response.status_code for response in responses) == [200, 409, 409, 409]
    refused = next(r for r in responses if r.status_code == 409).json()["detail"]
    assert refused == {"code": "AGENT_LIMIT_REACHED", "limit": 2}


async def test_the_trial_starts_with_the_first_active_agent(alone):
    env = alone  # noqa: F811
    await set_license(None)
    owner = await env.admin(await env.organization(), "owner")
    state = ok(await env.call(owner, "GET", "/api/v1/license"))
    assert (state["mode"], state["ends_at"], state["activation_limit"]) == ("trial", None, 50)
    assert (await add_agent(env, owner))[1].status_code == 200
    ends = datetime.fromisoformat(ok(await env.call(owner, "GET", "/api/v1/license"))["ends_at"])
    assert timedelta(days=29) < ends - datetime.now(UTC) <= timedelta(days=30)
    assert (await add_agent(env, owner))[1].status_code == 200
    again = datetime.fromisoformat(ok(await env.call(owner, "GET", "/api/v1/license"))["ends_at"])
    assert again == ends


async def test_bad_expired_and_smaller_keys(alone):
    env = alone  # noqa: F811
    owner = await env.admin(await env.organization(), "owner")
    await set_license(license_key(agents=10))
    for _ in range(3):
        assert (await add_agent(env, owner))[1].status_code == 200

    async def install(key: str, **extra):
        return await env.call(owner, "PUT", "/api/v1/license", json={"key": key, **extra})

    for key, status, code in (
        ("zevyx-nonsense", 422, "LICENSE_KEY_INVALID"),
        (license_key(days=-1), 422, "LICENSE_KEY_EXPIRED"),
        (license_key(agents=2), 409, "LICENSE_WOULD_PAUSE_AGENTS"),
    ):
        response = await install(key)
        assert (response.status_code, response.json()["detail"]["code"]) == (status, code)
    assert ok(await env.call(owner, "GET", "/api/v1/license"))["agent_limit"] == 10
    state = ok(await install(license_key(agents=2), accept_pausing=True))
    assert len(state["paused_agents"]) == 1


async def test_one_tenant_cannot_manage_or_see_the_others(alone):
    env = alone  # noqa: F811
    owner = await env.admin(await env.organization(), "owner")
    neighbour = await env.admin(await env.organization(), "owner")
    await set_license(license_key(agents=1))
    mine, response = await add_agent(env, owner, "mine")
    assert response.status_code == 200
    async with env.sessions() as session:  # one above the limit, in the other organization
        await session.execute(
            text(
                "INSERT INTO agents (id, organization_id, name, status, activated_at) "
                "VALUES (:id, :org, 'secret-name', 'active', now())"
            ),
            {"id": uuid.uuid4(), "org": neighbour.organization_id},
        )
        await session.commit()
    state = ok(await env.call(owner, "GET", "/api/v1/license"))
    assert (state["can_manage"], state["installation_active_agents"]) == (False, None)
    assert state["active_agents"] == 1 and state["paused_agents"] == []
    for method, path, body in (
        ("PUT", "/api/v1/license", {"key": license_key()}),
        ("POST", f"/api/v1/agents/{mine}/keep-running", None),
    ):
        refused = await env.call(owner, method, path, json=body)
        assert refused.status_code == 403
        assert refused.json()["detail"]["code"] == "INSTALLATION_OWNER_REQUIRED"
    admin = await env.admin(owner.organization_id, "admin")
    assert (
        await env.call(admin, "PUT", "/api/v1/license", json={"key": license_key()})
    ).status_code == 403


async def test_server_command_shows_the_plan(alone):
    await set_license(None, ago(100))

    def show() -> str:
        return subprocess.run(
            [sys.executable, "-m", "app.cli.license", "show"],
            cwd=PROJECT_ROOT,
            env={
                **os.environ,
                "DATABASE_URL": TEST_DATABASE_URL,
                "PYTHONPATH": str(PROJECT_ROOT / "backend"),
            },
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    assert "Personal use only, not licensed for business" in await asyncio.to_thread(show)


async def test_csv_export_reads_like_a_table(env):  # noqa: F811
    o = await onboard(env)
    ok(
        await env.call(
            o.owner, "PATCH", f"/api/v1/agents/{o.agent_id}", json={"name": "=cmd()|bot"}
        )
    )
    async with mcp_client(env.mcp_url, o.agent_token) as client:
        name = ok(await env.call(o.owner, "GET", f"/api/v1/tools/{o.tool_id}"))["public_name"]
        await client.call_tool(name, {"invoice_id": "inv-2"})
    response = await env.http.get(
        f"{env.base}/api/v1/audit-events/export",
        params={"since": ago(0.1).isoformat(), "format": "csv"},
        headers={
            "Authorization": f"Bearer {o.owner.token}",
            "X-Organization-ID": str(o.owner.organization_id),
        },
    )
    assert response.headers["content-type"].startswith("text/csv")
    assert response.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"), newline="")))
    blocked = next(row for row in rows if row["reason_code"] == "RESOURCE_SCOPE_MISMATCH")
    assert blocked["agent"] == "'=cmd()|bot" and blocked["tool"] == name
    assert blocked["explanation"].startswith("Blocked: this agent's grant")
    assert any(row["note"] == "onboard invoices" for row in rows)
