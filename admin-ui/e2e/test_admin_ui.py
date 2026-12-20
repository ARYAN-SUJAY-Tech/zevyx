"""Browser end-to-end tests for the admin console (Playwright for Python).

Runs against the development stack, signing in through the dev OIDC issuer
exactly like a real administrator (Authorization Code + PKCE):

    export ASG_DEV_DATABASE_URL=...           # see dev/README.md
    (cd admin-ui && npm ci && npm run build)  # the gateway serves admin-ui/dist
    python dev/local_stack.py &
    pip install playwright==1.66.0 pytest-playwright==0.10.0 && playwright install chromium
    PYTHONPATH=backend:dev pytest admin-ui/e2e -v

Covers the M10A acceptance criteria: an administrator investigates a blocked
call from the overview to the audit trail without database access, and the
browser respects roles and tenant isolation. Every page is also checked for
Content-Security-Policy violations.
"""

from __future__ import annotations

import asyncio
import os
import re
import secrets
from collections.abc import Coroutine, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import Browser, Page, expect

ROOT = Path(__file__).resolve().parents[2]


def run_async[T](coroutine: Coroutine[object, object, T]) -> T:
    """Playwright's sync API owns this thread's event loop; run async work beside it."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coroutine).result()


GATEWAY = os.environ.get("ASG_E2E_GATEWAY", "http://127.0.0.1:8100")
UPSTREAM = os.environ.get("ASG_E2E_UPSTREAM", "http://127.0.0.1:9500")
IDP = os.environ.get("ASG_E2E_IDP", "http://127.0.0.1:9400")
ENV_FILE = ROOT / "dev" / ".env.local-stack"


def _stack_env() -> dict[str, str]:
    if not ENV_FILE.exists():
        return {}
    pairs = [line.split("=", 1) for line in ENV_FILE.read_text().splitlines() if "=" in line]
    return {key: value for key, value in pairs if not key.startswith("#")}


def _stack_up() -> bool:
    try:
        return httpx.get(f"{GATEWAY}/admin/config.json", timeout=3).status_code == 200
    except httpx.HTTPError:
        return False


pytestmark = pytest.mark.skipif(
    not _stack_up() or not _stack_env() or not os.environ.get("ASG_DEV_DATABASE_URL"),
    reason="start dev/local_stack.py, build admin-ui, and export the same ASG_DEV_DATABASE_URL",
)
# Letters with no look-alikes, so two runs never trip the gateway's confusable-name check.
RUN = "".join(secrets.choice("cdfhjkpqxyz") for _ in range(8))


class Console:
    """A signed-in browser session for one role, recording CSP violations."""

    def __init__(self, browser: Browser, role: str) -> None:
        self.context = browser.new_context(base_url=GATEWAY)
        self.page: Page = self.context.new_page()
        self.csp_violations: list[str] = []
        self.page.on(
            "console",
            lambda message: self.csp_violations.append(message.text)
            if "Content Security Policy" in message.text
            else None,
        )
        self.page.goto("/admin/")
        self.page.get_by_role("button", name="Sign in").click()
        self.page.wait_for_url(re.compile(rf"^{re.escape(IDP)}/authorize"))
        self.page.get_by_role("link", name=role, exact=True).click()
        expect(self.page.get_by_test_id("role")).to_have_text(role)

    def close(self) -> None:
        assert self.csp_violations == [], self.csp_violations
        self.context.close()


@pytest.fixture
def console(browser: Browser) -> Iterator[object]:
    opened: list[Console] = []

    def open_console(role: str) -> Console:
        session = Console(browser, role)
        opened.append(session)
        return session

    yield open_console
    for session in opened:
        session.close()


def api(token_key: str, method: str, path: str, **kwargs: object) -> httpx.Response:
    env = _stack_env()
    return httpx.request(
        method,
        f"{GATEWAY}{path}",
        headers={"Authorization": f"Bearer {env[token_key]}", "X-Organization-ID": env["ORG"]},
        timeout=30,
        **kwargs,  # type: ignore[arg-type]
    )


def submit_reason(page: Page, action: str, reason: str) -> None:
    page.get_by_role("button", name=action, exact=True).click()
    page.get_by_label(re.compile(rf"Reason for {re.escape(action.lower())}")).fill(reason)
    page.get_by_role("button", name=f"Confirm {action.lower()}").click()


# ---------------------------------------------------------------------------


def test_owner_onboards_and_operator_approves(console) -> None:
    httpx.post(f"{UPSTREAM}/_control/reset")
    owner = console("owner").page
    expect(owner.get_by_role("link", name="Team")).to_be_visible()

    owner.get_by_role("link", name="Upstreams").click()
    owner.get_by_label("Name").fill(f"billing-{RUN}")
    owner.get_by_label(re.compile("Endpoint URL")).fill(f"{UPSTREAM}/mcp")
    owner.get_by_label("Reason").fill("Onboard billing")
    owner.get_by_role("button", name="Register (starts disabled)").click()
    expect(owner.get_by_role("heading", name=re.compile(f"billing-{RUN}"))).to_be_visible()
    submit_reason(owner, "Enable", "Vendor review passed")
    expect(owner.locator("h1 .badge")).to_have_text("active")

    owner.get_by_role("button", name="Discover tools now").click()
    owner.get_by_role("link", name="Review proposals →").click()
    export_row = owner.get_by_role("row", name=re.compile("invoice_export"))
    expect(export_row).to_contain_text("Tries to override the AI's instructions")
    expect(export_row).to_contain_text("Asks for credentials")

    owner.get_by_role("link", name="invoice_read").first.click()
    expect(owner.locator(".untrusted pre").first).to_have_text("Read one invoice by ID.")
    owner.get_by_label("Tool").select_option(label="Create a new tool…")
    owner.get_by_label(re.compile("Public name")).fill(f"billing.read_{RUN}")
    owner.get_by_label("Operation name").fill("invoice.read")
    owner.get_by_label(re.compile("Resource type")).fill("invoice")
    owner.get_by_label(re.compile("JSON Pointer")).fill("/invoice_id")
    owner.get_by_label("Reason").fill("Expose invoice reads")
    owner.get_by_role("button", name="Accept and continue").click()
    expect(owner.get_by_role("heading", name=re.compile(f"billing.read_{RUN}"))).to_be_visible()
    tool_url = owner.url
    expect(owner.get_by_role("row", name=re.compile("proposed"))).to_be_visible()

    expect(owner.get_by_text("Step 2 of 3")).to_be_visible()  # opened for review

    operator = console("operator").page
    expect(operator.get_by_role("link", name="Team")).to_have_count(0)
    operator.goto("/admin/upstreams")
    expect(operator.get_by_role("heading", name="Register a server")).to_have_count(0)
    operator.goto(tool_url)
    expect(operator.get_by_role("button", name="Approve", exact=True)).to_be_disabled()
    operator.get_by_label(re.compile("I reviewed definition")).check()
    submit_reason(operator, "Approve", "Reviewed diff and flags")
    expect(operator.get_by_role("row", name=re.compile("approved"))).to_be_visible()
    submit_reason(operator, "Activate", "Release")  # the version row stays expanded
    expect(operator.locator("h1 .badge")).to_have_text("active")
    expect(operator.get_by_role("row", name=re.compile(r"^1\s+active"))).to_be_visible()


def test_changed_tool_is_accepted_again_with_its_access_rules(console) -> None:
    try:
        httpx.post(f"{UPSTREAM}/_control/drift")
        owner = console("owner").page
        owner.goto("/admin/upstreams")
        owner.get_by_role("link", name=f"billing-{RUN}").click()
        owner.get_by_role("button", name="Discover tools now").click()
        owner.get_by_role("link", name="Review proposals →").click()
        owner.get_by_role("row").filter(has_text="changed after it was approved").get_by_role(
            "link", name="invoice_read"
        ).click()
        expect(owner.get_by_text("This definition has warnings.")).to_be_visible()
        expect(owner.get_by_role("button", name="Reject", exact=True)).to_be_visible()
        # The rules come from the version in use; nobody has to retype them.
        expect(owner.get_by_label("Operation name")).to_have_value("invoice.read")
        expect(owner.get_by_label(re.compile("Resource type"))).to_have_value("invoice")
        expect(owner.get_by_label(re.compile("JSON Pointer"))).to_have_value("/invoice_id")
        owner.get_by_label("Reason").fill("Vendor confirmed the change")
        owner.get_by_role("button", name="Accept and continue").click()

        operator = console("operator").page
        expect(owner.get_by_text("Step 2 of 3")).to_be_visible()
        operator.goto(owner.url)
        operator.get_by_label(re.compile("I reviewed definition")).check()
        submit_reason(operator, "Approve", "Reviewed the change")
        expect(operator.get_by_text("Step 3 of 3")).to_be_visible()
        submit_reason(operator, "Activate", "Back in service")
        expect(operator.get_by_role("row", name=re.compile(r"^2\s+active"))).to_be_visible()
        expect(operator.locator("h1 .badge")).to_have_text("active")
    finally:
        httpx.post(f"{UPSTREAM}/_control/reset")


def test_auditor_is_read_only_but_sees_everything(console) -> None:
    auditor = console("auditor").page
    auditor.get_by_role("link", name="Upstreams").click()
    expect(auditor.get_by_role("heading", name="Register a server")).to_have_count(0)
    auditor.get_by_role("link", name="Team").click()
    expect(auditor.get_by_role("heading", name="Administrators")).to_be_visible()
    expect(auditor.get_by_role("heading", name="Invite an administrator")).to_have_count(0)
    auditor.get_by_role("link", name="Audit").click()
    expect(auditor.get_by_role("button", name="Download NDJSON")).to_be_visible()
    # The server enforces it too: an auditor's write is refused.
    response = api(
        "AUDITOR_TOKEN",
        "POST",
        "/api/v1/upstream-servers",
        json={"name": "x", "endpoint_url": f"{UPSTREAM}/mcp", "reason": "x"},
    )
    assert response.status_code == 403


def test_denied_call_is_traceable_in_the_console(console) -> None:
    import httpx2  # noqa: PLC0415
    from mcp import Client  # noqa: PLC0415
    from mcp.client.streamable_http import streamable_http_client  # noqa: PLC0415

    tools = api("OWNER_TOKEN", "GET", "/api/v1/tools").json()["data"]["items"]
    active = [tool for tool in tools if tool["status"] == "active"]
    if not active:
        pytest.skip("needs an active tool (run test_owner_onboards_and_operator_approves first)")
    tool = active[0]
    agent = api("OWNER_TOKEN", "POST", "/api/v1/agents", json={"name": f"denied-bot-{RUN}"}).json()[
        "data"
    ]
    secret = api(
        "OWNER_TOKEN", "POST", f"/api/v1/agents/{agent['id']}/credentials", json={}
    ).json()["data"]["client_secret"]
    api("OWNER_TOKEN", "POST", f"/api/v1/agents/{agent['id']}/activate")

    async def call() -> str:
        http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {secret}"}, timeout=30)
        async with (
            http,
            Client(streamable_http_client(f"{GATEWAY}/mcp/", http_client=http)) as client,
        ):
            result = await client.call_tool(tool["public_name"], {"invoice_id": "inv-1"})
            assert result.is_error  # no grant: default deny
            return str(result.meta["io.asg/correlationId"])

    correlation = run_async(call())
    owner = console("owner").page
    owner.goto("/admin/")
    owner.get_by_role("link", name=re.compile("Full audit trail")).click()
    owner.get_by_label("correlation id").fill(correlation)
    owner.get_by_role("button", name="Search").click()
    decision = owner.get_by_role("row", name=re.compile("authorization.decision"))
    expect(decision).to_have_count(1)  # the search has replaced the unfiltered list
    expect(decision).to_contain_text("denied")
    expect(decision).to_contain_text("NO_MATCHING_ALLOW")
    decision.click()  # expand: links to the agent and tool
    owner.get_by_role("link", name=agent["id"]).click()
    expect(owner.get_by_role("heading", name=re.compile(f"denied-bot-{RUN}"))).to_be_visible()
    expect(owner.get_by_text("No grants: every call is denied (default deny).")).to_be_visible()


def test_other_tenants_records_are_invisible_in_the_browser(console) -> None:
    sys_path = str(ROOT / "dev")
    import sys  # noqa: PLC0415

    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)
    import _common  # noqa: PLC0415

    other_org, subjects = run_async(_common.bootstrap_organization("E2E Other Tenant"))
    token = httpx.post(f"{IDP}/token", json={"sub": subjects["owner"]}).json()["access_token"]
    foreign = httpx.post(
        f"{GATEWAY}/api/v1/upstream-servers",
        headers={"Authorization": f"Bearer {token}", "X-Organization-ID": str(other_org)},
        json={"name": "foreign", "endpoint_url": f"{UPSTREAM}/mcp", "reason": "other tenant"},
        timeout=30,
    ).json()["data"]

    owner = console("owner").page
    owner.goto(f"/admin/upstreams/{foreign['id']}")
    expect(owner.get_by_role("alert")).to_contain_text("UPSTREAM_NOT_FOUND")
    owner.goto("/admin/upstreams")
    expect(owner.get_by_role("link", name="foreign", exact=True)).to_have_count(0)
    # The organization switcher offers only the user's own memberships.
    expect(owner.get_by_role("combobox", name="Organization")).to_have_count(0)
