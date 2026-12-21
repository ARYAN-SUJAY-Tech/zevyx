"""Browser test of built-in sign-in, against the one-command demo.

ASG_IMAGE=<image> docker compose -f compose.demo.yaml run --rm demo
pytest admin-ui/e2e-demo --browser chromium
"""

from __future__ import annotations

import os
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

BASE = f"http://localhost:{os.environ.get('ASG_DEMO_PORT', '8090')}"


@pytest.fixture
def page(browser: Browser) -> Page:
    context = browser.new_context(base_url=BASE)
    page = context.new_page()
    violations: list[str] = []
    page.on(
        "console",
        lambda m: violations.append(m.text) if "Content Security Policy" in m.text else None,
    )
    yield page
    context.close()
    assert violations == []


def sign_in(page: Page, email: str, password: str) -> None:
    page.goto("/admin/")
    page.get_by_label("Email").fill(email)
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Sign in").click()


def test_wrong_password_is_refused(page: Page) -> None:
    sign_in(page, f"nobody-{uuid.uuid4().hex[:8]}@example.com", "not-the-password")
    expect(page.get_by_role("alert")).to_contain_text("Wrong email or password")


def test_owner_issues_a_credential_and_gets_connection_code(page: Page) -> None:
    sign_in(page, "demo@example.com", "demo-gateway")
    expect(page.get_by_test_id("role")).to_have_text("owner")
    page.get_by_role("link", name="Agents", exact=True).click()
    page.get_by_role("link", name="billing-assistant").click()
    page.get_by_role("button", name=re.compile("Issue credential", re.I)).click()
    snippet = page.get_by_test_id("snippet")
    expect(snippet).to_contain_text(f"{BASE}/mcp/")
    expect(snippet).to_contain_text("asg_live_")
    page.get_by_role("button", name="Claude Code").click()
    expect(snippet).to_contain_text("claude mcp add --transport http")


def test_invited_member_must_replace_the_temporary_password(page: Page, browser: Browser) -> None:
    email = f"auditor-{uuid.uuid4().hex[:8]}@example.com"
    sign_in(page, "demo@example.com", "demo-gateway")
    page.get_by_role("link", name="Team", exact=True).click()
    page.get_by_label("Email").fill(email)
    page.get_by_label("Role").first.select_option("auditor")
    page.get_by_label("Reason").first.fill("Reads the audit trail")
    page.get_by_role("button", name=re.compile("Invite", re.I)).click()
    temporary = page.get_by_label("Temporary password").input_value()

    context = browser.new_context(base_url=BASE)
    member = context.new_page()
    sign_in(member, email, temporary)
    member.get_by_label("New password", exact=True).fill("my own long password")
    member.get_by_label("Repeat new password").fill("my own long password")
    member.get_by_role("button", name="Save and sign in").click()
    expect(member.get_by_test_id("role")).to_have_text("auditor")
    context.close()


def test_report_charts_the_demo_calls(page: Page) -> None:
    sign_in(page, "demo@example.com", "demo-gateway")
    page.get_by_role("link", name="Reports", exact=True).click()
    figures = page.locator(".figures")
    expect(figures).to_contain_text("Allowed")
    expect(page.locator(".chart path.allowed").first).to_be_visible()
    expect(page.locator(".chart path.blocked").first).to_be_visible()
    row = page.get_by_role("row").filter(has_text="billing-assistant")
    allowed, blocked = row.get_by_role("cell").all_inner_texts()[-3:-1]
    assert int(allowed) > 0 and int(blocked) > 0
    expect(page.get_by_text("RESOURCE_SCOPE_MISMATCH")).to_be_visible()

    page.get_by_role("button", name="24 hours").click()
    expect(page.get_by_role("heading", name="Requests per hour")).to_be_visible()
    with page.expect_download() as download:
        page.get_by_role("button", name="Download CSV").click()
    lines = download.value.path().read_text().splitlines()
    assert lines[0] == "start_utc,allowed,blocked,held_for_review" and len(lines) == 25

    page.emulate_media(media="print")  # what "Print or save as PDF" puts on paper
    expect(page.get_by_role("navigation")).to_be_hidden()
    expect(page.get_by_role("button", name="Download CSV")).to_be_hidden()
    expect(page.locator(".chart svg")).to_be_visible()


def test_console_shows_its_version_and_where_to_find_releases(page: Page) -> None:
    sign_in(page, "demo@example.com", "demo-gateway")
    # In view without scrolling, however long the page is.
    expect(page.get_by_text(re.compile(r"Version \d+\.\d+\.\d+"))).to_be_in_viewport()
    expect(page.get_by_role("link", name="See latest release")).to_have_attribute(
        "href", re.compile("/zevyx/releases$")
    )


def test_chosen_theme_survives_a_reload(page: Page) -> None:
    page.emulate_media(color_scheme="light")
    sign_in(page, "demo@example.com", "demo-gateway")
    page.get_by_role("button", name="Use dark theme").click()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")


def test_audit_explains_the_blocked_call_in_plain_language(page: Page) -> None:
    sign_in(page, "demo@example.com", "demo-gateway")
    page.get_by_role("link", name="Audit", exact=True).click()
    row = page.get_by_role("row").filter(has_text="RESOURCE_SCOPE_MISMATCH").first
    expect(row).to_contain_text("Blocked: this agent's grant does not cover this item")
    expect(row).to_contain_text("denied")


def test_license_page_shows_the_trial_and_refuses_a_bad_key(page: Page) -> None:
    sign_in(page, "demo@example.com", "demo-gateway")
    expect(page.get_by_text(re.compile(r"Trial: \d+ days left"))).to_be_in_viewport()
    page.get_by_role("link", name="License", exact=True).click()
    expect(page.get_by_test_id("usage")).to_contain_text("(limit: 50)")
    page.get_by_label("License key").fill("zevyx-not-a-real-key")
    page.get_by_role("button", name="Install license").click()
    expect(page.get_by_role("alert")).to_contain_text("not a valid ZEVYX license key")
    expect(page.get_by_role("link", name="Write an email")).to_have_attribute(
        "href", re.compile("^mailto:")
    )


def test_audit_downloads_as_a_readable_table(page: Page) -> None:
    sign_in(page, "demo@example.com", "demo-gateway")
    page.get_by_role("link", name="Audit", exact=True).click()
    with page.expect_download() as download:
        page.get_by_role("button", name="Download CSV").click()
    text = download.value.path().read_text(encoding="utf-8-sig")
    assert text.startswith("time_utc,event,result,explanation,")
    assert "billing-assistant" in text and "this agent's grant does not cover this item" in text


def run_demo(*scene: str) -> str:
    """Run the same command as the README. Fails if the demo does."""
    done = subprocess.run(
        ["docker", "compose", "-f", "compose.demo.yaml", "run", "--rm", "demo", *scene],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def approve_changed_tool(page: Page) -> None:
    """Approve the newest definition through the API, as an owner."""

    def api(method: str, path: str, body: Any = None) -> Any:
        response = page.request.fetch(f"/api/v1{path}", method=method, data=body, headers=headers)
        assert response.ok, response.text()
        return response.json()["data"]

    headers: dict[str, str] = {}
    login = {"email": "demo@example.com", "password": "demo-gateway"}
    headers["Authorization"] = f"Bearer {api('POST', '/auth/local/login', login)['token']}"
    headers["X-Organization-ID"] = api("GET", "/organizations")["items"][0]["id"]
    tools = api("GET", "/tools")["items"]
    tool = next(item for item in tools if item["public_name"] == "billing.invoice_read")
    proposals = api("GET", "/tool-proposals?status=pending")["items"]
    proposal = next(item for item in proposals if item["upstream_name"] == "invoice_read")
    digest = {"definition_digest": proposal["definition_digest"], "reason": "Reviewed"}
    authorization = {
        "operation": "invoice.read",
        "permission_code": "tool.invoke",
        "resource_type": "invoice",
        "resource_id_pointer": "/invoice_id",
    }
    versions = f"/tools/{tool['id']}/versions"
    body = {**digest, "proposal_id": proposal["id"], "authorization": authorization}
    version = api("POST", versions, body)
    api("POST", f"{versions}/{version['id']}/approve", digest)
    api("POST", f"{versions}/{version['id']}/activate", {"reason": "Go live"})


def test_overview_follows_the_demo_without_a_reload(page: Page) -> None:
    run_demo()  # recent activity is short, and the other tests' sign-ins fill it
    sign_in(page, "demo@example.com", "demo-gateway")
    alert = page.get_by_role("heading", name="Quarantined tool versions")
    decisions = page.get_by_role("row").filter(has_text="RESOURCE_SCOPE_MISMATCH")
    expect(decisions.first).to_be_visible()
    expect(alert).to_be_hidden()
    before = decisions.first.inner_text()

    run_demo()
    expect(decisions.first).not_to_have_text(before, timeout=25_000, use_inner_text=True)

    # Twice: the scene must also work after a changed tool was approved.
    for _ in range(2):
        assert "Change detected" in run_demo("rug-pull")
        expect(alert).to_be_visible(timeout=25_000)
        expect(page.locator(".chart path.review").first).to_be_visible()
        approve_changed_tool(page)
        expect(alert).to_be_hidden(timeout=25_000)
