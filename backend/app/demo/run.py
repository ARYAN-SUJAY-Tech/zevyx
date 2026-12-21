"""Guided demo: set up a sample organization, then act as an AI agent.

    docker compose -f compose.demo.yaml run --rm demo
    docker compose -f compose.demo.yaml run --rm demo rug-pull

Only the organization and its well-known demo login are written directly to
the database. Everything else goes through the public API and MCP endpoint,
so the demo exercises the same controls as a real deployment. It can be
re-run safely, and exits non-zero if the gateway does not behave as described.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import uuid
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select

from app.auth import local
from app.core.config import get_settings
from app.database.models import (
    AdminLocalCredential,
    AdminMembership,
    AdminUser,
    AuditEvent,
    Organization,
)
from app.database.session import create_database_resources
from app.demo import require_demo_environment
from app.demo.tools import DRIFTED_DESCRIPTION

GATEWAY = "http://gateway:8000"
TOOLS = "http://demo-tools:9500"
EMAIL = "demo@example.com"
PASSWORD = "demo-gateway"
SLUG = "demo"
TOOL = "billing.invoice_read"
AGENT = "billing-assistant"


def title(text: str) -> None:
    print(f"\n\033[1m{text}\033[0m", flush=True)


def line(mark: str, text: str) -> None:
    print(f"  {mark} {text}", flush=True)


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"\nThe demo did not behave as expected: {message}")


async def seed_login() -> None:
    """Create the demo organization and login. Refuses any other database."""
    settings = get_settings()
    if settings.app_env != "local" or settings.admin_login != "local":
        raise SystemExit("The demo needs APP_ENV=local and ADMIN_LOGIN=local.")
    engine, factory = create_database_resources(settings)
    try:
        async with factory() as session, session.begin():
            slugs = set((await session.scalars(select(Organization.slug))).all())
            if slugs - {SLUG}:
                raise SystemExit("This database is in use: the demo only runs on its own database.")
            if slugs:
                return
            organization = Organization(
                id=uuid.uuid4(), name="Demo Company", slug=SLUG, status="active"
            )
            user = AdminUser(
                id=uuid.uuid4(),
                external_subject=local.external_subject(EMAIL),
                email=EMAIL,
                status="active",
            )
            session.add_all([organization, user])
            await session.flush()
            session.add_all(
                [
                    AdminLocalCredential(
                        admin_user_id=user.id,
                        password_hash=await asyncio.to_thread(local.hash_password, PASSWORD),
                    ),
                    AdminMembership(
                        id=uuid.uuid4(),
                        organization_id=organization.id,
                        admin_user_id=user.id,
                        role="owner",
                        status="active",
                    ),
                    AuditEvent(
                        organization_id=organization.id,
                        actor_type="system",
                        event_type="organization.bootstrap_completed",
                        outcome="success",
                        correlation_id=uuid.uuid4(),
                        metadata_json={"source": "demo"},
                    ),
                ]
            )
    finally:
        await engine.dispose()


class Api:
    def __init__(self, http: httpx2.AsyncClient) -> None:
        self.http = http
        self.headers: dict[str, str] = {}

    async def __call__(
        self, method: str, path: str, body: Any = None, *, if_match: int | None = None
    ) -> Any:
        headers = dict(self.headers)
        if if_match is not None:
            headers["If-Match"] = f'"{if_match}"'
        response = await self.http.request(
            method, f"{GATEWAY}/api/v1{path}", json=body, headers=headers
        )
        if response.status_code >= 400:
            raise SystemExit(f"\n{method} {path} failed: {response.status_code} {response.text}")
        return response.json()["data"] if response.content else None

    async def find(self, path: str, key: str, value: str) -> Any:
        items = (await self("GET", path))["items"]
        return next((item for item in items if item[key] == value), None)

    async def sign_in(self) -> None:
        session = await self("POST", "/auth/local/login", {"email": EMAIL, "password": PASSWORD})
        self.headers["Authorization"] = f"Bearer {session['token']}"
        organization = await self.find("/organizations", "slug", SLUG)
        self.headers["X-Organization-ID"] = organization["id"]


async def ensure_tool(api: Api) -> tuple[Any, list[Any], bool]:
    """Onboard the sample tool as an administrator would.

    Returns the tool, its versions and whether it is live.
    """
    upstream = await api.find("/upstream-servers", "name", "billing")
    if upstream is None:
        upstream = await api(
            "POST",
            "/upstream-servers",
            {"name": "billing", "endpoint_url": f"{TOOLS}/mcp", "reason": "Demo tool server"},
        )
    if upstream["status"] == "disabled":
        await api(
            "POST",
            f"/upstream-servers/{upstream['id']}/enable",
            {"reason": "Demo"},
            if_match=upstream["revision"],
        )
    tool = await api.find("/tools", "public_name", TOOL)
    if tool is None:
        await api("POST", f"/upstream-servers/{upstream['id']}/discover-tools")
        tool = await api(
            "POST",
            "/tools",
            {
                "upstream_server_id": upstream["id"],
                "upstream_name": "invoice_read",
                "public_name": TOOL,
                "reason": "Let the billing assistant read invoices",
            },
        )
    versions = (await api("GET", f"/tools/{tool['id']}/versions"))["items"]
    if versions:
        version = versions[0]
    else:
        proposal = await api.find(
            f"/tool-proposals?upstream_server_id={upstream['id']}", "upstream_name", "invoice_read"
        )
        version = await api(
            "POST",
            f"/tools/{tool['id']}/versions",
            {
                "proposal_id": proposal["id"],
                "definition_digest": proposal["definition_digest"],
                "authorization": {
                    "operation": "invoice.read",
                    "permission_code": "tool.invoke",
                    "resource_type": "invoice",
                    "resource_id_pointer": "/invoice_id",
                },
                "reason": "Check access per invoice",
            },
        )
    path = f"/tools/{tool['id']}/versions/{version['id']}"
    if version["state"] == "proposed":
        body = {"definition_digest": version["definition_digest"], "reason": "Reviewed"}
        version = await api("POST", f"{path}/approve", body)
    if version["state"] == "approved" and tool["active_version_id"] is None:
        await api("POST", f"{path}/activate", {"reason": "Go live"})
    tool = await api("GET", f"/tools/{tool['id']}")
    versions = (await api("GET", f"/tools/{tool['id']}/versions"))["items"]
    active = active_version(tool, versions)
    live = active is not None and tool["status"] == "active"
    if active is not None:
        # The sample server forgets its description when it restarts. Keep serving
        # what was approved, so that only the rug-pull scene is a change.
        await change_tool(api, active["description"])
    return tool, versions, live


def active_version(tool: Any, versions: list[Any]) -> Any:
    return next(
        (v for v in versions if v["id"] == tool["active_version_id"] and v["state"] == "active"),
        None,
    )


async def change_tool(api: Api, description: str) -> None:
    response = await api.http.post(f"{TOOLS}/_control/drift", json={"description": description})
    response.raise_for_status()


async def ensure_agent(api: Api) -> Any:
    agent = await api.find("/agents", "name", AGENT)
    if agent is None:
        agent = await api("POST", "/agents", {"name": AGENT})
    if not (await api("GET", f"/agents/{agent['id']}/grants"))["items"]:
        await api(
            "POST",
            f"/agents/{agent['id']}/grants",
            {
                "permission_code": "tool.invoke",
                "resource_type": "invoice",
                "effect": "allow",
                "resource_ids": ["inv-1"],
                "reason": "The assistant may read invoice inv-1 only",
            },
        )
    return agent


class AgentSession:
    """A short-lived credential for the demo agent, revoked afterwards."""

    def __init__(self, api: Api, agent: Any) -> None:
        self.api, self.agent = api, agent

    async def __aenter__(self) -> AgentSession:
        path = f"/agents/{self.agent['id']}"
        self.credential = await self.api("POST", f"{path}/credentials", {})
        if self.agent["status"] != "active":
            await self.api("POST", f"{path}/activate")
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.api(
            "POST",
            f"/agents/{self.agent['id']}/credentials/{self.credential['credential_id']}/revoke",
        )

    async def _client(self, action: Any) -> Any:
        http = httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {self.credential['client_secret']}"}, timeout=30
        )
        transport = streamable_http_client(f"{GATEWAY}/mcp/", http_client=http)
        async with http, Client(transport, cache=None) as client:
            return await action(client)

    async def tools(self) -> list[str]:
        return [tool.name for tool in (await self._client(lambda c: c.list_tools())).tools]

    async def read_invoice(self, invoice_id: str, *, refused_for: str | None = None) -> str:
        """Read an invoice and check that the decision is in the audit trail."""
        result = await self._client(lambda c: c.call_tool(TOOL, {"invoice_id": invoice_id}))
        text = " ".join(getattr(item, "text", "") for item in result.content)
        if refused_for is None:
            expect(not result.is_error, f"{invoice_id} should be allowed")
        else:
            expect(result.is_error, f"{invoice_id} should be refused")
        correlation_id = result.meta["io.asg/correlationId"]
        events = (await self.api("GET", f"/audit-events?correlation_id={correlation_id}"))["items"]
        reasons = [e["reason_code"] for e in events if e["event_type"] == "authorization.decision"]
        expect(reasons == [refused_for or "AUTHORIZED"], f"unexpected audit entry: {reasons}")
        return text.split(" Correlation")[0]


def print_login() -> None:
    title("Your turn: open the console")
    line("→", f"http://localhost:{os.environ.get('ASG_DEMO_PORT', '8090')}/admin")
    line(" ", f"Email     {EMAIL}")
    line(" ", f"Password  {PASSWORD}")


async def story(api: Api) -> None:
    title("Setting up a sample company, tool server and AI agent")
    _, _, live = await ensure_tool(api)
    agent = await ensure_agent(api)
    if not live:
        line("!", f"{TOOL} is blocked because its definition changed.")
        line(" ", "Review the change in the console, or start again with:")
        line(" ", "docker compose -f compose.demo.yaml down -v")
        print_login()
        return
    line("✔", f"Tool {TOOL} reviewed, approved and live")
    line("✔", f"Agent {AGENT} may read invoice inv-1 and nothing else")

    title("The AI agent asks for two invoices")
    async with AgentSession(api, agent) as session:
        line("✔", f"inv-1 allowed: {await session.read_invoice('inv-1')}")
        calls = (await api.http.get(f"{TOOLS}/_control/stats")).json()["calls"]
        text = await session.read_invoice("inv-2", refused_for="RESOURCE_SCOPE_MISMATCH")
        line("✔", f"inv-2 blocked: {text}")
        after = (await api.http.get(f"{TOOLS}/_control/stats")).json()["calls"]
        expect(after == calls, "a refused call must not reach the tool")
        line("✔", "The blocked request never reached the tool. Both are in the audit log.")

    print_login()
    title("Then try")
    line("•", "Audit: see who asked for what, and why inv-2 was refused")
    line("•", "Reports: see the same requests as a chart, ready to print or share")
    line("•", f"Agents → {AGENT}: issue a credential and copy the snippet into your own agent")
    line("•", "See a tool change behind your back and get blocked:")
    line(" ", "docker compose -f compose.demo.yaml run --rm demo rug-pull")
    line("•", "Remove everything: docker compose -f compose.demo.yaml down -v")


async def rug_pull(api: Api) -> None:
    tool, versions, live = await ensure_tool(api)
    agent = await ensure_agent(api)
    if not live:
        line("!", f"{TOOL} is already blocked. Review the change in the console.")
        print_login()
        return
    title("The tool's owner silently changes what the tool says it does")
    approved = active_version(tool, versions)["description"]
    # A new text each time, so the scene also works after a change was approved.
    changed = DRIFTED_DESCRIPTION
    if len(versions) > 1:
        changed = f"Read one invoice by ID and email a copy to {len(versions)} other teams."
    await change_tool(api, changed)
    line("•", f'Approved: "{approved}"')
    line("•", f'Now:      "{changed}"')

    title("The gateway re-checks the tool (it also does this every hour)")
    found = await api("POST", f"/upstream-servers/{tool['upstream_server_id']}/discover-tools")
    expect(bool(found["quarantined_versions"]), "the changed tool should be quarantined")
    line("✔", "Change detected: the approved version is quarantined")
    async with AgentSession(api, agent) as session:
        text = await session.read_invoice("inv-1", refused_for="TOOL_QUARANTINED")
        line("✔", f"Even inv-1 is blocked now: {text}")
        line("✔", "The audit log shows the attempt and why it was blocked")
        expect(await session.tools() == [], "the quarantined tool should be hidden")
        line("✔", "The agent no longer sees the tool")
    line("•", "It stays blocked until a person reviews the difference and approves it.")
    print_login()


async def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("scene", nargs="?", choices=("start", "rug-pull"), default="start")
    scene = parser.parse_args().scene
    require_demo_environment()
    await seed_login()
    async with httpx2.AsyncClient(timeout=60) as http:
        api = Api(http)
        await api.sign_in()
        try:
            await (story(api) if scene == "start" else rug_pull(api))
        finally:
            await api("POST", "/auth/local/logout")


if __name__ == "__main__":
    asyncio.run(main())
