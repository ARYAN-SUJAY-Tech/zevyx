"""End-to-end MCP interoperability tests (WP6.4).

A real MCP SDK client talks to the real gateway application over HTTP, which
talks to a controlled real MCP upstream, with PostgreSQL as the only store.
Both protocol eras are exercised: ``mode="auto"`` negotiates 2026-07-28 via
``server/discover``; ``mode="legacy"`` forces the ``initialize`` handshake.
Every denial asserts that the upstream received zero tool calls.

Opt-in: set ASG_TEST_DATABASE_URL to a dedicated disposable database.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import socket
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
import uvicorn
from conftest import license_key
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError
from mcp.types import PaginatedRequestParams
from mcp_upstream_fixture import ControlledUpstream, running_upstream
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.auth.principals import AdminPrincipal
from app.core.config import Settings
from app.database.models import (
    Agent,
    AgentCredential,
    AgentPermissionGrant,
    AuditEvent,
    Organization,
    Permission,
    Tool,
    ToolPermissionRequirement,
    ToolVersion,
    UpstreamServer,
)
from app.main import create_app
from app.mcp_gateway import server as gateway_server
from app.mcp_gateway.reconciler import reconcile_stale_dispatches
from app.services.credentials import issue_credential
from app.services.tool_versions import activate_tool_version

TEST_DATABASE_URL = os.getenv("ASG_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="set ASG_TEST_DATABASE_URL to a dedicated PostgreSQL test database",
)
PROJECT_ROOT = Path(__file__).parents[2]
MODES = ["auto", "legacy"]
INPUT_SCHEMA = {
    "type": "object",
    "properties": {"invoice_id": {"type": "string", "minLength": 1}},
    "required": ["invoice_id"],
    "additionalProperties": False,
}
AUTHZ_CONFIG = {
    "authorization": {"operation": "invoice.read", "resource_id_argument": "invoice_id"}
}


def _alembic(*args: str) -> None:
    assert TEST_DATABASE_URL is not None
    environment = os.environ.copy()
    environment["DATABASE_URL"] = TEST_DATABASE_URL
    environment["PYTHONPATH"] = str(PROJECT_ROOT / "backend")
    subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=PROJECT_ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    if args == ("upgrade", "head"):
        # In a thread: some tests migrate from inside a running event loop.
        with ThreadPoolExecutor(1) as pool:
            pool.submit(asyncio.run, set_license(license_key())).result()


async def set_license(key: str | None, trial_started_at: datetime | None = None) -> None:
    """The shared test database holds far more agents than a trial allows."""
    assert TEST_DATABASE_URL is not None
    database_engine = create_async_engine(TEST_DATABASE_URL)
    async with database_engine.begin() as connection:
        await connection.execute(
            text("UPDATE license_state SET license_key = :key, trial_started_at = :trial"),
            {"key": key, "trial": trial_started_at},
        )
    await database_engine.dispose()


@pytest.fixture(scope="module", autouse=True)
def apply_migrations() -> None:
    _alembic("upgrade", "head")


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    assert TEST_DATABASE_URL is not None
    database_engine = create_async_engine(TEST_DATABASE_URL, pool_pre_ping=True)
    try:
        yield database_engine
    finally:
        await database_engine.dispose()


@pytest.fixture
def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------


@dataclass
class Tenant:
    organization_id: uuid.UUID
    agent_id: uuid.UUID
    credential_id: uuid.UUID
    token: str
    upstream_id: uuid.UUID
    tools: dict[str, uuid.UUID] = field(default_factory=dict)
    versions: dict[str, list[uuid.UUID]] = field(default_factory=dict)


async def _permission_id(session: AsyncSession) -> uuid.UUID:
    permission_id = await session.scalar(
        select(Permission.id).where(Permission.code == "tool.invoke")
    )
    assert permission_id is not None
    return permission_id


async def seed_tenant(
    sessions: async_sessionmaker[AsyncSession], endpoint: str, *, label: str = "tenant"
) -> Tenant:
    async with sessions() as session:
        organization = Organization(name=f"{label}", slug=f"{label}-{uuid.uuid4()}")
        session.add(organization)
        await session.flush()
        agent = Agent(organization_id=organization.id, name=f"{label}-agent", status="active")
        session.add(agent)
        await session.flush()
        credential, token = await issue_credential(
            session, organization_id=organization.id, agent=agent, expires_at=None
        )
        upstream = UpstreamServer(
            organization_id=organization.id,
            name=f"{label}-upstream",
            transport="streamable_http",
            endpoint_url=endpoint,
            status="active",
        )
        session.add(upstream)
        await session.flush()
        tenant = Tenant(
            organization_id=organization.id,
            agent_id=agent.id,
            credential_id=credential.id,
            token=token,
            upstream_id=upstream.id,
        )
        await session.commit()
    return tenant


async def add_tool(
    sessions: async_sessionmaker[AsyncSession],
    tenant: Tenant,
    name: str,
    *,
    allow: list[str] | None = None,
    deny: list[str] | None = None,
    output_schema: dict[str, Any] | None = None,
    timeout_ms: int = 5_000,
    upstream_id: uuid.UUID | None = None,
    input_schema: dict[str, Any] | None = None,
) -> uuid.UUID:
    async with sessions() as session:
        permission_id = await _permission_id(session)
        tool = Tool(
            organization_id=tenant.organization_id,
            upstream_server_id=upstream_id or tenant.upstream_id,
            public_name=name,
            upstream_name="read",
            description=f"{name} description",
            input_schema=input_schema or INPUT_SCHEMA,
            output_schema=output_schema,
            status="disabled",
            timeout_ms=timeout_ms,
            configuration=AUTHZ_CONFIG,
        )
        session.add(tool)
        await session.flush()
        version = ToolVersion(
            organization_id=tenant.organization_id,
            tool_id=tool.id,
            version_number=1,
            input_schema=input_schema or INPUT_SCHEMA,
            output_schema=output_schema,
            configuration=AUTHZ_CONFIG,
            state="active",  # direct seeding; the governance API path is in test_control_plane
        )
        session.add(version)
        await session.flush()
        tool.active_version_id = version.id
        tool.status = "active"
        session.add(
            ToolPermissionRequirement(
                organization_id=tenant.organization_id,
                tool_id=tool.id,
                operation="invoice.read",
                permission_id=permission_id,
                resource_type=f"invoice:{name}",
            )
        )
        for effect, ids in (("allow", allow), ("deny", deny)):
            if ids:
                session.add(
                    AgentPermissionGrant(
                        organization_id=tenant.organization_id,
                        agent_id=tenant.agent_id,
                        permission_id=permission_id,
                        effect=effect,
                        resource_type=f"invoice:{name}",
                        resource_scope={"mode": "allowlist", "resource_ids": ids},
                    )
                )
        await session.commit()
        tenant.tools[name] = tool.id
        tenant.versions[name] = [version.id]
        return tool.id


async def events_for(
    sessions: async_sessionmaker[AsyncSession], correlation_id: str
) -> list[AuditEvent]:
    async with sessions() as session:
        rows = await session.scalars(
            select(AuditEvent)
            .where(AuditEvent.correlation_id == uuid.UUID(correlation_id))
            .order_by(AuditEvent.occurred_at)
        )
        return list(rows.all())


# ---------------------------------------------------------------------------
# Running gateway
# ---------------------------------------------------------------------------


@dataclass
class Environment:
    upstream: ControlledUpstream
    url: str
    sessions: async_sessionmaker[AsyncSession]


@contextlib.asynccontextmanager
async def running_gateway(settings: Settings) -> AsyncIterator[str]:
    application = create_app(settings)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(application, log_level="critical", lifespan="on", ws="none")
    )
    task = asyncio.create_task(server.serve(sockets=[sock]))
    for _ in range(500):
        if server.started:
            break
        await asyncio.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{port}/mcp/"
    finally:
        server.should_exit = True
        server.force_exit = True
        with contextlib.suppress(Exception):
            await asyncio.wait_for(task, timeout=5)
        sock.close()


def gateway_settings(upstream: ControlledUpstream, **overrides: Any) -> Settings:
    assert TEST_DATABASE_URL is not None
    values: dict[str, Any] = {
        "app_env": "test",
        "log_level": "CRITICAL",
        "database_url": TEST_DATABASE_URL,
        "upstream_allowed_destinations": [upstream.origin],
        "upstream_allow_private_networks": True,
        "invocation_reconcile_interval_seconds": 0,
        "mcp_max_tools_per_page": 2,
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
async def env(sessions) -> AsyncIterator[Environment]:
    async with running_upstream() as upstream:
        async with running_gateway(gateway_settings(upstream)) as url:
            yield Environment(upstream=upstream, url=url, sessions=sessions)


@contextlib.asynccontextmanager
async def mcp_client(url: str, token: str, mode: str = "auto") -> AsyncIterator[Client]:
    http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30)
    async with http:
        async with Client(
            streamable_http_client(url, http_client=http), mode=mode, cache=None
        ) as client:
            yield client


def _text(result: Any) -> str:
    return " ".join(getattr(item, "text", "") for item in result.content)


def _correlation(result: Any) -> str:
    return str(result.meta[gateway_server.CORRELATION_META_KEY])


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
async def test_handshake_and_tools_list_show_only_allowed_tools(env, mode):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    await add_tool(env.sessions, tenant, "invoice_read", allow=["inv-1"])
    await add_tool(env.sessions, tenant, "invoice_nogrant")
    await add_tool(env.sessions, tenant, "invoice_denied", allow=["inv-1"], deny=["inv-1"])
    async with mcp_client(env.url, tenant.token, mode) as client:
        if mode == "legacy":
            assert client.session.protocol_version != "2026-07-28"
        else:
            assert client.session.protocol_version == "2026-07-28"
        listing = await client.list_tools()
    assert [tool.name for tool in listing.tools] == ["invoice_read"]
    assert listing.tools[0].input_schema == INPUT_SCHEMA
    assert env.upstream.calls == 0


async def test_pagination_is_stable_and_cursors_are_tenant_bound(env):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint, label="paged")
    other = await seed_tenant(env.sessions, env.upstream.endpoint, label="other")
    for name in ("tool_c", "tool_a", "tool_b"):
        await add_tool(env.sessions, tenant, name, allow=["inv-1"])
    async with mcp_client(env.url, tenant.token) as client:
        first = await client.session.list_tools()
        assert [tool.name for tool in first.tools] == ["tool_a", "tool_b"]
        assert first.next_cursor
        assert first.ttl_ms == 0 and first.cache_scope == "private"
        second = await client.session.list_tools(
            params=PaginatedRequestParams(cursor=first.next_cursor)
        )
        assert [tool.name for tool in second.tools] == ["tool_c"]
        assert second.next_cursor is None
    async with mcp_client(env.url, other.token) as client:
        with pytest.raises(MCPError):
            await client.session.list_tools(params=PaginatedRequestParams(cursor=first.next_cursor))


async def test_revocation_is_visible_immediately(env):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    await add_tool(env.sessions, tenant, "invoice_read", allow=["inv-1"])
    async with mcp_client(env.url, tenant.token) as client:
        assert [tool.name for tool in (await client.list_tools()).tools] == ["invoice_read"]
        async with env.sessions() as session:
            await session.execute(
                update(AgentPermissionGrant)
                .where(AgentPermissionGrant.agent_id == tenant.agent_id)
                .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )
            await session.commit()
        assert (await client.list_tools()).tools == []
        result = await client.call_tool("invoice_read", {"invoice_id": "inv-1"})
    assert result.is_error
    assert env.upstream.calls == 0


# ---------------------------------------------------------------------------
# Invocation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
async def test_allowed_call_is_audited_before_and_after_dispatch(env, mode):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    await add_tool(env.sessions, tenant, "invoice_read", allow=["inv-1"])
    async with mcp_client(env.url, tenant.token, mode) as client:
        result = await client.call_tool("invoice_read", {"invoice_id": "inv-1"})
    assert result.is_error is False
    assert _text(result) == "ok"
    assert env.upstream.calls == 1
    assert env.upstream.last_arguments == {"invoice_id": "inv-1"}
    # The inbound agent credential never reaches the upstream (I-6).
    assert all("authorization" not in headers for headers in env.upstream.request_headers)
    events = await events_for(env.sessions, _correlation(result))
    assert [(event.event_type, event.outcome) for event in events] == [
        ("authorization.decision", "success"),
        ("tool.dispatch", "success"),
        ("tool.execution", "success"),
    ]
    assert events[0].occurred_at <= events[1].occurred_at <= events[2].occurred_at
    assert all(event.tool_version_id == tenant.versions["invoice_read"][0] for event in events[1:])


@pytest.mark.parametrize("mode", MODES)
async def test_denied_resource_is_not_dispatched(env, mode):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    await add_tool(env.sessions, tenant, "invoice_read", allow=["inv-1"])
    async with mcp_client(env.url, tenant.token, mode) as client:
        result = await client.call_tool("invoice_read", {"invoice_id": "inv-999"})
    assert result.is_error
    assert gateway_server.MSG_NOT_AVAILABLE in _text(result)
    assert env.upstream.calls == 0
    events = await events_for(env.sessions, _correlation(result))
    assert [(event.event_type, event.outcome) for event in events] == [
        ("authorization.decision", "denied")
    ]


async def test_explicit_deny_overrides_allow_end_to_end(env):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    await add_tool(env.sessions, tenant, "invoice_denied", allow=["inv-1"], deny=["inv-1"])
    async with mcp_client(env.url, tenant.token) as client:
        result = await client.call_tool("invoice_denied", {"invoice_id": "inv-1"})
    assert result.is_error
    assert env.upstream.calls == 0


async def test_cross_tenant_call_is_indistinguishable_from_unknown_tool(env):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint, label="a")
    other = await seed_tenant(env.sessions, env.upstream.endpoint, label="b")
    await add_tool(env.sessions, other, "other_tenant_tool", allow=["inv-1"])
    async with mcp_client(env.url, tenant.token) as client:
        cross = await client.call_tool("other_tenant_tool", {"invoice_id": "inv-1"})
        missing = await client.call_tool("no_such_tool", {"invoice_id": "inv-1"})
    strip = lambda result: _text(result).split(" Correlation ID")[0]  # noqa: E731
    assert strip(cross) == strip(missing) == gateway_server.MSG_NOT_AVAILABLE
    assert env.upstream.calls == 0


@pytest.mark.parametrize("revocation", ["credential", "agent", "organization"])
async def test_revoked_principal_cannot_connect_or_call(env, revocation):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    await add_tool(env.sessions, tenant, "invoice_read", allow=["inv-1"])
    async with env.sessions() as session:
        if revocation == "credential":
            statement: Any = (
                update(AgentCredential)
                .where(AgentCredential.id == tenant.credential_id)
                .values(status="revoked")
            )
        elif revocation == "agent":
            statement = update(Agent).where(Agent.id == tenant.agent_id).values(status="disabled")
        else:
            statement = (
                update(Organization)
                .where(Organization.id == tenant.organization_id)
                .values(status="suspended")
            )
        await session.execute(statement)
        await session.commit()
    with pytest.raises(BaseException):  # noqa: B017 - the SDK surfaces 401 as a transport error
        async with mcp_client(env.url, tenant.token) as client:
            await client.call_tool("invoice_read", {"invoice_id": "inv-1"})
    # Pin the reason: authentication itself is refused, on every exchange.
    async with httpx2.AsyncClient(timeout=30) as http:
        response = await http.post(
            env.url, json={}, headers={"Authorization": f"Bearer {tenant.token}"}
        )
    assert response.status_code == 401
    assert response.json() == {"error": {"code": "INVALID_AGENT_CREDENTIAL"}}
    assert env.upstream.calls == 0


async def test_authorization_audit_failure_blocks_execution(env, engine):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    await add_tool(env.sessions, tenant, "invoice_read", allow=["inv-1"])
    trigger = f"asg_test_fail_audit_{tenant.organization_id.hex}"
    async with engine.begin() as connection:
        await connection.execute(
            text(
                f"CREATE FUNCTION {trigger}() RETURNS trigger AS $$ BEGIN "
                "IF NEW.event_type = 'authorization.decision' AND NEW.organization_id = "
                f"'{tenant.organization_id}' THEN RAISE EXCEPTION 'injected audit failure'; "
                "END IF; RETURN NEW; END; $$ LANGUAGE plpgsql"
            )
        )
        await connection.execute(
            text(
                f"CREATE TRIGGER {trigger} BEFORE INSERT ON audit_events "
                f"FOR EACH ROW EXECUTE FUNCTION {trigger}()"
            )
        )
    try:
        async with mcp_client(env.url, tenant.token) as client:
            result = await client.call_tool("invoice_read", {"invoice_id": "inv-1"})
    finally:
        async with engine.begin() as connection:
            await connection.execute(text(f"DROP TRIGGER {trigger} ON audit_events"))
            await connection.execute(text(f"DROP FUNCTION {trigger}()"))
    assert result.is_error
    assert gateway_server.MSG_GATEWAY_ERROR in _text(result)
    assert env.upstream.calls == 0


@pytest.mark.parametrize("mode", MODES)
async def test_invalid_arguments_are_rejected_without_dispatch(env, mode):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    await add_tool(env.sessions, tenant, "invoice_read", allow=["inv-1"])
    async with mcp_client(env.url, tenant.token, mode) as client:
        result = await client.call_tool(
            "invoice_read", {"invoice_id": "inv-1", "organization_id": "x"}
        )
    assert gateway_server.MSG_INVALID_ARGUMENTS in _text(result)
    assert env.upstream.calls == 0


async def test_timeout_after_dispatch_is_outcome_unknown(env):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    await add_tool(env.sessions, tenant, "invoice_read", allow=["inv-1"], timeout_ms=500)
    env.upstream.delay_seconds = 3
    async with mcp_client(env.url, tenant.token) as client:
        result = await client.call_tool("invoice_read", {"invoice_id": "inv-1"})
    assert gateway_server.MSG_UNKNOWN in _text(result)
    assert env.upstream.calls == 1
    events = await events_for(env.sessions, _correlation(result))
    assert events[-1].event_type == "tool.execution"
    assert events[-1].outcome == "unknown"
    assert events[-1].reason_code == "UPSTREAM_TIMEOUT"


async def test_oversized_response_is_cut_and_outcome_unknown(env):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    await add_tool(env.sessions, tenant, "invoice_read", allow=["inv-1"])
    env.upstream.mode = "oversize"
    async with mcp_client(env.url, tenant.token) as client:
        result = await client.call_tool("invoice_read", {"invoice_id": "inv-1"})
    assert gateway_server.MSG_UNKNOWN in _text(result)
    events = await events_for(env.sessions, _correlation(result))
    assert events[-1].reason_code == "RESPONSE_TOO_LARGE"
    assert events[-1].metadata_json["response_bytes"] <= 1_048_576 + 131_072


async def test_malformed_structured_output_is_withheld(env):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    await add_tool(
        env.sessions,
        tenant,
        "invoice_read",
        allow=["inv-1"],
        output_schema={
            "type": "object",
            "properties": {"total": {"type": "number"}},
            "required": ["total"],
        },
    )
    env.upstream.structured = {"total": "not-a-number"}
    async with mcp_client(env.url, tenant.token) as client:
        result = await client.session.call_tool("invoice_read", {"invoice_id": "inv-1"})
    assert gateway_server.MSG_WITHHELD in _text(result)
    events = await events_for(env.sessions, _correlation(result))
    assert events[-1].reason_code == "RESULT_WITHHELD_OUTPUT_SCHEMA"


async def test_rejected_endpoint_port_is_never_contacted(env):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    async with env.sessions() as session:
        rogue = UpstreamServer(
            organization_id=tenant.organization_id,
            name="rogue-port",
            transport="streamable_http",
            endpoint_url=f"http://127.0.0.1:{env.upstream.port + 1}/mcp",
            status="active",
        )
        session.add(rogue)
        await session.commit()
    await add_tool(env.sessions, tenant, "invoice_read", allow=["inv-1"], upstream_id=rogue.id)
    async with mcp_client(env.url, tenant.token) as client:
        result = await client.call_tool("invoice_read", {"invoice_id": "inv-1"})
    assert gateway_server.MSG_NOT_DISPATCHED in _text(result)
    events = await events_for(env.sessions, _correlation(result))
    assert events[-1].reason_code == "DESTINATION_NOT_ALLOWLISTED"
    assert env.upstream.requests == 0


MODERN_META = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientInfo": {"name": "raw-test-client", "version": "1"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


async def _raw_tools_call(env: Environment, token: str, body_name: str, headers: dict[str, str]):
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": body_name, "arguments": {"invoice_id": "inv-1"}, "_meta": MODERN_META},
    }
    async with httpx2.AsyncClient(timeout=30) as http:
        return await http.post(
            env.url,
            content=json.dumps(body),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2026-07-28",
                **headers,
            },
        )


@pytest.mark.parametrize(
    ("body_name", "headers"),
    [
        ("invoice_read", {"Mcp-Method": "tools/list", "Mcp-Name": "invoice_read"}),
        ("invoice_denied", {"Mcp-Method": "tools/call", "Mcp-Name": "invoice_read"}),
        ("invoice_read", {"Mcp-Method": "tools/call", "Mcp-Name": "invoice_denied"}),
        ("invoice_read", {"Mcp-Method": "tools/call"}),
    ],
)
async def test_mismatched_routing_headers_are_rejected_before_authorization(
    env, body_name, headers
):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    await add_tool(env.sessions, tenant, "invoice_read", allow=["inv-1"])
    await add_tool(env.sessions, tenant, "invoice_denied", allow=["inv-1"], deny=["inv-1"])
    response = await _raw_tools_call(env, tenant.token, body_name, headers)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == -32020
    assert env.upstream.calls == 0


async def test_matching_routing_headers_control_case_executes_once(env):
    """Control for the mismatch tests: the same raw request is valid when consistent."""
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    await add_tool(env.sessions, tenant, "invoice_read", allow=["inv-1"])
    response = await _raw_tools_call(
        env, tenant.token, "invoice_read", {"Mcp-Method": "tools/call", "Mcp-Name": "invoice_read"}
    )
    assert response.status_code == 200
    assert response.json()["result"]["isError"] is False
    assert env.upstream.calls == 1


# ---------------------------------------------------------------------------
# Versions, reconciler and migration
# ---------------------------------------------------------------------------


async def test_rollback_re_points_active_version_and_is_audited(env):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    tool_id = await add_tool(env.sessions, tenant, "invoice_read", allow=["inv-1"])
    v2_schema = {**INPUT_SCHEMA, "properties": {"invoice_id": {"type": "string", "maxLength": 8}}}
    async with env.sessions() as session:
        v2 = ToolVersion(
            organization_id=tenant.organization_id,
            tool_id=tool_id,
            version_number=2,
            input_schema=v2_schema,
            configuration=AUTHZ_CONFIG,
            state="approved",
        )
        session.add(v2)
        await session.commit()
    admin = AdminPrincipal(
        admin_user_id=uuid.uuid4(),
        membership_id=uuid.uuid4(),
        organization_id=tenant.organization_id,
        role="owner",
        issuer="https://idp.example",
        subject="admin",
    )
    async with env.sessions() as session:
        await activate_tool_version(
            session, principal=admin, tool_id=tool_id, version_id=v2.id, reason="ship v2"
        )
    async with mcp_client(env.url, tenant.token) as client:
        (listed,) = (await client.list_tools()).tools
        assert listed.input_schema == v2_schema
    async with env.sessions() as session:
        await activate_tool_version(
            session,
            principal=admin,
            tool_id=tool_id,
            version_id=tenant.versions["invoice_read"][0],
            reason="roll back",
        )
        audit = (
            await session.scalars(
                select(AuditEvent.reason_code)
                .where(
                    AuditEvent.tool_id == tool_id,
                    AuditEvent.event_type == "tool.version.activated",
                )
                .order_by(AuditEvent.occurred_at)
            )
        ).all()
    assert audit == ["TOOL_VERSION_ACTIVATED", "TOOL_VERSION_ROLLBACK"]
    async with mcp_client(env.url, tenant.token) as client:
        (listed,) = (await client.list_tools()).tools
        assert listed.input_schema == INPUT_SCHEMA


async def test_database_enforces_one_valid_active_version(env):
    tenant = await seed_tenant(env.sessions, env.upstream.endpoint)
    tool_a = await add_tool(env.sessions, tenant, "tool_a", allow=["inv-1"])
    await add_tool(env.sessions, tenant, "tool_b", allow=["inv-1"])
    async with env.sessions() as session:
        with pytest.raises(DBAPIError):  # another tool's version
            await session.execute(
                update(Tool)
                .where(Tool.id == tool_a)
                .values(active_version_id=tenant.versions["tool_b"][0])
            )
            await session.flush()
        await session.rollback()
    async with env.sessions() as session:
        with pytest.raises(DBAPIError):  # active without a version
            await session.execute(
                update(Tool).where(Tool.id == tool_a).values(active_version_id=None)
            )
            await session.flush()
        await session.rollback()
    async with env.sessions() as session:
        with pytest.raises(DBAPIError):  # published versions are immutable
            await session.execute(
                update(ToolVersion)
                .where(ToolVersion.id == tenant.versions["tool_a"][0])
                .values(change_summary="edited")
            )
            await session.flush()
        await session.rollback()


async def test_reconciler_marks_stale_dispatch_unknown_once(sessions):
    async with running_upstream() as upstream:
        tenant = await seed_tenant(sessions, upstream.endpoint)
    correlation_id = uuid.uuid4()
    async with sessions() as session:
        session.add(
            AuditEvent(
                organization_id=tenant.organization_id,
                actor_type="agent",
                actor_id=tenant.agent_id,
                agent_id=tenant.agent_id,
                credential_id=tenant.credential_id,
                event_type="tool.dispatch",
                outcome="success",
                correlation_id=correlation_id,
                metadata_json={"execution_state": "dispatched"},
            )
        )
        await session.commit()
    later = datetime.now(UTC) + timedelta(seconds=600)
    assert await reconcile_stale_dispatches(sessions, stale_after_seconds=300, now=later) >= 1
    await reconcile_stale_dispatches(sessions, stale_after_seconds=300, now=later)
    events = await events_for(sessions, str(correlation_id))
    terminal = [event for event in events if event.event_type == "tool.execution"]
    assert len(terminal) == 1
    assert terminal[0].outcome == "unknown"
    assert terminal[0].reason_code == "RECONCILED_STALE_DISPATCH"


async def test_migration_0008_backfills_active_versions(sessions, engine):
    _alembic("downgrade", "0007_credential_rotation")
    try:
        organization_id, tool_id = uuid.uuid4(), uuid.uuid4()
        async with engine.begin() as connection:
            await connection.execute(
                text("INSERT INTO organizations (id, name, slug) VALUES (:id, 'bf', :slug)"),
                {"id": organization_id, "slug": f"bf-{organization_id}"},
            )
            upstream_id = uuid.uuid4()
            await connection.execute(
                text(
                    "INSERT INTO upstream_servers (id, organization_id, name, transport, "
                    "endpoint_url, status) VALUES (:id, :org, 'u', 'streamable_http', "
                    "'https://x.example/mcp', 'active')"
                ),
                {"id": upstream_id, "org": organization_id},
            )
            await connection.execute(
                text(
                    "INSERT INTO tools (id, organization_id, upstream_server_id, public_name, "
                    "upstream_name, input_schema, status, configuration) VALUES "
                    "(:id, :org, :up, 'legacy_tool', 'legacy', '{\"type\":\"object\"}', "
                    "'active', CAST(:config AS jsonb))"
                ),
                {
                    "id": tool_id,
                    "org": organization_id,
                    "up": upstream_id,
                    "config": json.dumps(AUTHZ_CONFIG),
                },
            )
    finally:
        _alembic("upgrade", "head")
    async with sessions() as session:
        tool = await session.scalar(select(Tool).where(Tool.id == tool_id))
        assert tool is not None and tool.active_version_id is not None
        version = await session.scalar(
            select(ToolVersion).where(ToolVersion.id == tool.active_version_id)
        )
        assert version is not None
        assert version.version_number == 1
        assert version.configuration == AUTHZ_CONFIG
