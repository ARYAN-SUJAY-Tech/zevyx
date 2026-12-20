"""Team management and audit API, end to end (real OIDC, gateway, PostgreSQL).

Opt-in: set ASG_TEST_DATABASE_URL to a dedicated disposable database.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from test_control_plane import Admin, apply_migrations, env, ok, onboard  # noqa: F401
from test_mcp_interoperability import TEST_DATABASE_URL

from app import __version__
from app.database.models import AuditEvent

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="set ASG_TEST_DATABASE_URL to a dedicated PostgreSQL test database",
)


async def invite(env, admin: Admin, role: str, subject: str | None = None):
    subject = subject or f"invited-{uuid.uuid4().hex[:8]}"
    response = await env.call(
        admin,
        "POST",
        "/api/v1/memberships",
        json={
            "subject": subject,
            "role": role,
            "email": f"{subject}@example.com",
            "reason": "join the team",
        },
    )
    return response, subject


# --- team management -----------------------------------------------------------


async def test_invited_admin_can_sign_in_and_is_cut_off_when_disabled(env):
    organization_id = await env.organization()
    owner = await env.admin(organization_id, "owner")
    response, subject = await invite(env, owner, "admin")
    membership = ok(response, 201)
    assert membership["role"] == "admin" and membership["subject"] == subject
    newcomer = Admin(env.idp.token(subject), uuid.UUID(membership["id"]), organization_id)
    assert (await env.call(newcomer, "GET", "/api/v1/tools")).status_code == 200

    ok(
        await env.call(
            owner,
            "PATCH",
            f"/api/v1/memberships/{membership['id']}",
            json={"status": "disabled", "reason": "left the company"},
        )
    )
    blocked = await env.call(newcomer, "GET", "/api/v1/tools")
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "ORGANIZATION_ACCESS_DENIED"


@pytest.mark.parametrize(
    ("actor_role", "target_role", "expected"),
    [
        ("owner", "owner", 201),
        ("owner", "admin", 201),
        ("admin", "operator", 201),
        ("admin", "auditor", 201),
        ("admin", "admin", 403),  # no escalation to peer/higher roles
        ("admin", "owner", 403),
        ("operator", "auditor", 403),
        ("auditor", "auditor", 403),
    ],
)
async def test_invite_escalation_rules(env, actor_role, target_role, expected):
    organization_id = await env.organization()
    actor = await env.admin(organization_id, actor_role)
    response, _ = await invite(env, actor, target_role)
    assert response.status_code == expected, response.text


async def test_admin_cannot_modify_owners_or_admins(env):
    organization_id = await env.organization()
    owner = await env.admin(organization_id, "owner")
    admin = await env.admin(organization_id, "admin")
    for target in (owner, admin):
        response = await env.call(
            admin,
            "PATCH",
            f"/api/v1/memberships/{target.membership_id}",
            json={"role": "auditor", "reason": "x"},
        )
        assert response.status_code == 403
    operator = ok((await invite(env, admin, "operator"))[0], 201)
    promoted = await env.call(
        admin,
        "PATCH",
        f"/api/v1/memberships/{operator['id']}",
        json={"role": "admin", "reason": "promote"},
    )
    assert promoted.status_code == 403  # admins cannot create admins by promotion either


async def test_last_owner_cannot_be_removed(env):
    organization_id = await env.organization()
    owner = await env.admin(organization_id, "owner")
    path = f"/api/v1/memberships/{owner.membership_id}"
    for body in ({"role": "admin", "reason": "x"}, {"status": "disabled", "reason": "x"}):
        response = await env.call(owner, "PATCH", path, json=body)
        assert response.status_code == 409 and response.json()["detail"]["code"] == "LAST_OWNER"
    ok((await invite(env, owner, "owner"))[0], 201)
    assert (
        ok(await env.call(owner, "PATCH", path, json={"role": "admin", "reason": "handover"}))[
            "role"
        ]
        == "admin"
    )


async def test_team_routes_are_tenant_scoped(env):
    organization_id = await env.organization()
    owner = await env.admin(organization_id, "owner")
    other = await env.admin(await env.organization(), "owner")
    response = await env.call(
        other,
        "PATCH",
        f"/api/v1/memberships/{owner.membership_id}",
        json={"role": "auditor", "reason": "takeover"},
    )
    assert response.status_code == 404
    listed = ok(await env.call(other, "GET", "/api/v1/memberships"))["items"]
    assert [item["id"] for item in listed] == [str(other.membership_id)]
    duplicate, subject = await invite(env, owner, "operator")
    again, _ = await invite(env, owner, "auditor", subject=subject)
    assert duplicate.status_code == 201 and again.status_code == 409
    operator = await env.admin(organization_id, "operator")
    assert (await env.call(operator, "GET", "/api/v1/memberships")).status_code == 403


# --- audit search and export ------------------------------------------------------


async def test_audit_search_filters_and_paginates(env):
    o = await onboard(env)
    auditor = await env.admin(o.owner.organization_id, "auditor")
    everything = ok(await env.call(auditor, "GET", "/api/v1/audit-events?limit=200"))["items"]
    assert len(everything) >= 10
    times = [item["occurred_at"] for item in everything]
    assert times == sorted(times, reverse=True)  # newest first

    family = ok(await env.call(auditor, "GET", "/api/v1/audit-events?event_type=tool.version."))
    assert family["items"] and all(
        item["event_type"].startswith("tool.version.") for item in family["items"]
    )

    seen: list[str] = []
    cursor = None
    while True:
        query = "/api/v1/audit-events?limit=3" + (f"&cursor={cursor}" if cursor else "")
        page = ok(await env.call(auditor, "GET", query))
        seen.extend(item["id"] for item in page["items"])
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == [item["id"] for item in everything]  # complete, no duplicates

    first = ok(await env.call(auditor, "GET", "/api/v1/audit-events?limit=1"))
    stolen = await env.call(
        o.owner, "GET", f"/api/v1/audit-events?limit=1&cursor={first['next_cursor']}"
    )
    assert stolen.status_code == 422  # cursors are bound to the caller

    other = await env.admin(await env.organization(), "owner")
    others = ok(await env.call(other, "GET", "/api/v1/audit-events"))["items"]
    assert all(item["organization_id"] == str(other.organization_id) for item in others)


async def test_audit_correlation_lookup_after_a_tool_call(env):
    from test_control_plane import invoke, public_name

    o = await onboard(env)
    result = await invoke(env, o.agent_token, await public_name(env, o.owner, o.tool_id))
    correlation = result.meta["io.asg/correlationId"]
    trail = ok(await env.call(o.owner, "GET", f"/api/v1/audit-events?correlation_id={correlation}"))
    assert sorted(item["event_type"] for item in trail["items"]) == [
        "authorization.decision",
        "tool.dispatch",
        "tool.execution",
    ]


async def test_audit_export_streams_ndjson_for_a_bounded_window(env):
    o = await onboard(env)
    since = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    response = await env.http.get(
        f"{env.base}/api/v1/audit-events/export",
        params={"since": since},
        headers={
            "Authorization": f"Bearer {o.owner.token}",
            "X-Organization-ID": str(o.owner.organization_id),
        },
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    records = [json.loads(line) for line in response.text.splitlines() if line]
    assert records and all(r["organization_id"] == str(o.owner.organization_id) for r in records)
    times = [r["occurred_at"] for r in records]
    assert times == sorted(times)  # oldest first for ingestion
    too_wide = await env.http.get(
        f"{env.base}/api/v1/audit-events/export",
        params={"since": (datetime.now(UTC) - timedelta(days=40)).isoformat()},
        headers={
            "Authorization": f"Bearer {o.owner.token}",
            "X-Organization-ID": str(o.owner.organization_id),
        },
    )
    assert too_wide.status_code == 422
    blocked = await env.http.get(
        f"{env.base}/api/v1/audit-events/export",
        params={"since": since},
        headers={
            "Authorization": f"Bearer {o.operator.token}",
            "X-Organization-ID": str(o.owner.organization_id),
        },
    )
    assert blocked.status_code == 403


# --- audit summary (Reports page) --------------------------------------------------


async def test_audit_summary_counts_decisions_changes_and_quiet_days(env):
    from test_control_plane import invoke, public_name

    o = await onboard(env)
    name = await public_name(env, o.owner, o.tool_id)
    await invoke(env, o.agent_token, name)
    await invoke(env, o.agent_token, "no.such_tool")
    now = datetime.now(UTC)
    async with env.sessions() as session, session.begin():
        for reason in ("TOOL_QUARANTINED", "NO_MATCHING_ALLOW"):
            session.add(
                AuditEvent(
                    organization_id=o.owner.organization_id,
                    occurred_at=now - timedelta(days=3),
                    actor_type="system",
                    event_type="authorization.decision",
                    outcome="denied",
                    reason_code=reason,
                    correlation_id=uuid.uuid4(),
                )
            )

    async def summary(admin: Admin, **params: str):
        return await env.http.get(
            f"{env.base}/api/v1/audit-events/summary",
            params=params,
            headers={
                "Authorization": f"Bearer {admin.token}",
                "X-Organization-ID": str(admin.organization_id),
            },
        )

    since = (now - timedelta(days=7)).isoformat()
    auditor = await env.admin(o.owner.organization_id, "auditor")
    data = ok(await summary(auditor, since=since))
    assert data["bucket"] == "day" and len(data["series"]) == 8
    assert data["totals"] == {"allowed": 1, "blocked": 2, "review": 1}
    for key, total in data["totals"].items():
        assert sum(item[key] for item in data["series"]) == total
        assert sum(item[key] for item in data["agents"]) == total
        assert sum(item[key] for item in data["tools"]) == total
    assert data["series"][4]["blocked"] == data["series"][4]["review"] == 1
    assert {item["name"] for item in data["tools"]} == {name, None}
    assert data["tool_count"] == 1 and data["agent_count"] == 1
    assert {item["code"]: item["count"] for item in data["reasons"]} == {
        "TOOL_UNKNOWN": 1,
        "TOOL_QUARANTINED": 1,
        "NO_MATCHING_ALLOW": 1,
    }
    assert data["executions"] == {"success": 1}
    assert data["changes"]["tool.version.approved"] == 1

    day = ok(await summary(auditor, since=(now - timedelta(hours=24)).isoformat()))
    assert day["bucket"] == "hour" and len(day["series"]) == 25
    assert day["totals"] == {"allowed": 1, "blocked": 1, "review": 0}

    other = await env.admin(await env.organization(), "owner")
    empty = ok(await summary(other, since=since))
    assert empty["totals"] == {"allowed": 0, "blocked": 0, "review": 0}
    assert empty["agents"] == empty["tools"] == empty["reasons"] == []

    too_wide = await summary(auditor, since=(now - timedelta(days=120)).isoformat())
    assert too_wide.status_code == 422
    assert too_wide.json()["detail"]["code"] == "INVALID_SUMMARY_WINDOW"
    naive = await summary(auditor, since="2026-12-01T00:00:00")
    assert naive.status_code == 422


async def test_profile_reports_the_gateway_version_to_signed_in_administrators(env):
    owner = await env.admin(await env.organization(), "owner")
    assert ok(await env.call(owner, "GET", "/api/v1/me"))["gateway_version"] == __version__
    anonymous = await env.http.get(f"{env.base}/api/v1/me")
    assert anonymous.status_code == 401 and __version__ not in anonymous.text
