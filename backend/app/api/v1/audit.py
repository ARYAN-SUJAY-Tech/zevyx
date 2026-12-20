"""Audit trail search and export (production usability).

``GET /api/v1/audit-events`` searches the organization's append-only audit
trail with filters and an opaque, tenant- and caller-bound cursor (newest
first). ``GET /api/v1/audit-events/export`` streams a bounded time window: NDJSON
for SIEM ingestion (Splunk, Datadog, Elastic, …), or CSV for people.
``GET /api/v1/audit-events/summary`` counts the same rows for the Reports page
(ADR 0015): nothing is stored twice, so a report always matches the trail.

Audit rows contain identifiers, codes, digests and hashed resource references
only; secrets and raw tool arguments/results are never written to audit
(I-6). Reads are scoped to the caller's organization and themselves leave no
audit row (they change nothing).
"""

from __future__ import annotations

import csv
import io
import json
import uuid
from collections.abc import AsyncIterator, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.admin import require_admin_roles
from app.auth.principals import AdminPrincipal
from app.core.config import Settings, get_settings
from app.database.models import AdminUser, Agent, AuditEvent, Tool
from app.database.session import get_db_session
from app.governance.common import READ_ROLES, GovernanceError
from app.mcp_gateway.cursors import CursorCodec, InvalidCursorError
from app.reasons import explain

router = APIRouter(prefix="/api/v1/audit-events", tags=["audit"])

MAX_EXPORT_WINDOW = timedelta(days=31)
MAX_EXPORT_ROWS = 200_000
EXPORT_BATCH = 1_000
MAX_SUMMARY_WINDOW = timedelta(days=92)
HOURLY_UP_TO = timedelta(days=2)
SUMMARY_TOP = 10
# A refusal that ends when someone reviews the tool, as opposed to a rule saying no.
REVIEW_REASON = "TOOL_QUARANTINED"
REPORTED_CHANGES = (
    "tool.version.approved",
    "tool.version.quarantined",
    "tool.version.revoked",
    "grant.created",
    "grant.revoked",
)
_codecs: dict[int, CursorCodec] = {}


def _codec(settings: Settings) -> CursorCodec:
    key = id(settings)
    if key not in _codecs:
        _codecs[key] = CursorCodec(settings.mcp_cursor_secret)
    return _codecs[key]


def serialize(event: AuditEvent) -> dict[str, Any]:
    def text(value: Any) -> str | None:
        return str(value) if value is not None else None

    return {
        "id": str(event.id),
        "occurred_at": event.occurred_at.isoformat(),
        "organization_id": text(event.organization_id),
        "event_type": event.event_type,
        "outcome": event.outcome,
        "reason_code": event.reason_code,
        "actor_type": event.actor_type,
        "actor_id": text(event.actor_id),
        "agent_id": text(event.agent_id),
        "credential_id": text(event.credential_id),
        "tool_id": text(event.tool_id),
        "tool_version_id": text(event.tool_version_id),
        "policy_id": text(event.policy_id),
        "policy_version": event.policy_version,
        "correlation_id": str(event.correlation_id),
        "request_id": event.request_id,
        "resource_type": event.resource_type,
        "resource_reference_hash": event.resource_reference_hash,
        "metadata": event.metadata_json,
    }


def _filters(
    organization_id: uuid.UUID,
    *,
    event_type: str | None,
    outcome: str | None,
    agent_id: uuid.UUID | None,
    tool_id: uuid.UUID | None,
    correlation_id: uuid.UUID | None,
    since: datetime | None,
    until: datetime | None,
) -> list[Any]:
    clauses: list[Any] = [AuditEvent.organization_id == organization_id]
    if event_type:
        # "tool." selects a family; anything else matches exactly.
        clauses.append(
            AuditEvent.event_type.startswith(event_type)
            if event_type.endswith(".")
            else AuditEvent.event_type == event_type
        )
    if outcome:
        clauses.append(AuditEvent.outcome == outcome)
    if agent_id:
        clauses.append(AuditEvent.agent_id == agent_id)
    if tool_id:
        clauses.append(AuditEvent.tool_id == tool_id)
    if correlation_id:
        clauses.append(AuditEvent.correlation_id == correlation_id)
    if since:
        clauses.append(AuditEvent.occurred_at >= since)
    if until:
        clauses.append(AuditEvent.occurred_at < until)
    return clauses


def _aware(value: datetime | None, name: str) -> datetime | None:
    if value is not None and value.tzinfo is None:
        raise GovernanceError(422, "TIMEZONE_REQUIRED", parameter=name)
    return value


@router.get("")
async def search(
    event_type: str | None = Query(default=None, max_length=100),
    outcome: str | None = Query(default=None, pattern="^(success|denied|failure|error|unknown)$"),
    agent_id: uuid.UUID | None = None,
    tool_id: uuid.UUID | None = None,
    correlation_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None, max_length=1024),
    principal: AdminPrincipal = Depends(require_admin_roles(*READ_ROLES)),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    clauses = _filters(
        principal.organization_id,
        event_type=event_type,
        outcome=outcome,
        agent_id=agent_id,
        tool_id=tool_id,
        correlation_id=correlation_id,
        since=_aware(since, "since"),
        until=_aware(until, "until"),
    )
    codec = _codec(settings)
    if cursor:
        try:
            position = codec.decode(
                cursor, organization_id=principal.organization_id, agent_id=principal.membership_id
            )
            stamp, _, last_id = position.partition("|")
            after_time, after_id = datetime.fromisoformat(stamp), uuid.UUID(last_id)
        except (InvalidCursorError, ValueError):
            raise GovernanceError(422, "INVALID_CURSOR") from None
        clauses.append(
            or_(
                AuditEvent.occurred_at < after_time,
                and_(AuditEvent.occurred_at == after_time, AuditEvent.id < after_id),
            )
        )
    rows = list(
        (
            await session.scalars(
                select(AuditEvent)
                .where(*clauses)
                .order_by(AuditEvent.occurred_at.desc(), AuditEvent.id.desc())
                .limit(limit + 1)
            )
        ).all()
    )
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = codec.encode(
            organization_id=principal.organization_id,
            agent_id=principal.membership_id,
            after=f"{last.occurred_at.isoformat()}|{last.id}",
        )
    return {"data": {"items": [serialize(row) for row in rows], "next_cursor": next_cursor}}


CSV_COLUMNS = (
    "time_utc",
    "event",
    "result",
    "explanation",
    "reason_code",
    "agent",
    "tool",
    "administrator",
    "note",
    "requested_tool",
    "resource_type",
    "correlation_id",
)


def _csv_cell(value: Any) -> str:
    """Names and notes are untrusted: a spreadsheet must not run one as a formula."""
    text = "" if value is None else str(value)
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def _csv_lines(rows: Iterable[Iterable[Any]]) -> bytes:
    buffer = io.StringIO()
    csv.writer(buffer).writerows([_csv_cell(value) for value in row] for row in rows)
    return buffer.getvalue().encode()


async def _csv_batch(
    session: AsyncSession, organization_id: uuid.UUID, batch: list[AuditEvent]
) -> bytes:
    async def names(id_column: Any, name_column: Any, ids: set[Any], *where: Any) -> dict[Any, str]:
        ids.discard(None)
        if not ids:
            return {}
        rows = await session.execute(
            select(id_column, name_column).where(id_column.in_(ids), *where)
        )
        return {key: name for key, name in rows.all() if name}

    agents = await names(
        Agent.id,
        Agent.name,
        {event.agent_id for event in batch},
        Agent.organization_id == organization_id,
    )
    tools = await names(
        Tool.id,
        Tool.public_name,
        {event.tool_id for event in batch},
        Tool.organization_id == organization_id,
    )
    # Actors of this organization's own events, so no other tenant's accounts.
    administrators = await names(
        AdminUser.id,
        AdminUser.email,
        {event.actor_id for event in batch if event.actor_type == "admin"},
    )
    return _csv_lines(
        (
            event.occurred_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"),
            event.event_type,
            event.outcome,
            explain(event.reason_code),
            event.reason_code,
            agents.get(event.agent_id, event.agent_id),
            tools.get(event.tool_id, event.tool_id),
            administrators.get(event.actor_id, event.actor_id)
            if event.actor_type == "admin"
            else None,
            event.metadata_json.get("reason"),
            event.metadata_json.get("requested_tool"),
            event.resource_type,
            event.correlation_id,
        )
        for event in batch
    )


@router.get("/export")
async def export(
    request: Request,
    since: datetime,
    until: datetime | None = None,
    event_type: str | None = Query(default=None, max_length=100),
    format: Literal["ndjson", "csv"] = "ndjson",
    principal: AdminPrincipal = Depends(require_admin_roles("owner", "admin", "auditor")),
) -> StreamingResponse:
    """Stream the window ``[since, until)`` oldest-first as NDJSON or CSV (≤ 31 days)."""
    start = _aware(since, "since")
    assert start is not None
    end = _aware(until, "until") or datetime.now(UTC)
    if end <= start or end - start > MAX_EXPORT_WINDOW:
        raise GovernanceError(422, "INVALID_EXPORT_WINDOW", max_days=MAX_EXPORT_WINDOW.days)
    factory: async_sessionmaker[AsyncSession] | None = getattr(
        request.app.state, "session_factory", None
    )
    if factory is None:
        raise GovernanceError(503, "DATABASE_UNAVAILABLE")
    clauses = _filters(
        principal.organization_id,
        event_type=event_type,
        outcome=None,
        agent_id=None,
        tool_id=None,
        correlation_id=None,
        since=start,
        until=end,
    )

    async def lines() -> AsyncIterator[bytes]:
        sent = 0
        position: tuple[datetime, uuid.UUID] | None = None
        if format == "csv":
            # The byte order mark makes spreadsheets read names as UTF-8.
            yield b"\xef\xbb\xbf" + _csv_lines([CSV_COLUMNS])
        async with factory() as session:
            while sent < MAX_EXPORT_ROWS:
                statement = select(AuditEvent).where(*clauses)
                if position is not None:
                    statement = statement.where(
                        or_(
                            AuditEvent.occurred_at > position[0],
                            and_(
                                AuditEvent.occurred_at == position[0],
                                AuditEvent.id > position[1],
                            ),
                        )
                    )
                batch = list(
                    (
                        await session.scalars(
                            statement.order_by(AuditEvent.occurred_at, AuditEvent.id).limit(
                                EXPORT_BATCH
                            )
                        )
                    ).all()
                )
                if not batch:
                    return
                if format == "csv":
                    yield await _csv_batch(session, principal.organization_id, batch)
                for event in batch if format == "ndjson" else ():
                    yield (json.dumps(serialize(event), separators=(",", ":")) + "\n").encode()
                sent += len(batch)
                position = (batch[-1].occurred_at, batch[-1].id)
        # Truncated at MAX_EXPORT_ROWS: a final marker tells the consumer to narrow the window.
        if format == "csv":
            yield _csv_lines([[f"Stopped after {MAX_EXPORT_ROWS} rows: choose a later start"]])
            return
        yield (json.dumps({"truncated": True, "max_rows": MAX_EXPORT_ROWS}) + "\n").encode()

    filename = f"audit-{start.date()}-{end.date()}.{format}"
    return StreamingResponse(
        lines(),
        media_type="text/csv" if format == "csv" else "application/x-ndjson",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


def _decision_counts() -> tuple[ColumnElement[int], ColumnElement[int], ColumnElement[int]]:
    """Allowed, blocked and held for review. Every decision is exactly one of them."""
    allowed = AuditEvent.outcome == "success"
    review = and_(
        AuditEvent.outcome != "success",
        func.coalesce(AuditEvent.reason_code, "") == REVIEW_REASON,
    )
    return (
        func.count().filter(allowed),
        func.count().filter(
            AuditEvent.outcome != "success",
            func.coalesce(AuditEvent.reason_code, "") != REVIEW_REASON,
        ),
        func.count().filter(review),
    )


def _counts(allowed: int, blocked: int, review: int) -> dict[str, int]:
    return {"allowed": allowed, "blocked": blocked, "review": review}


@router.get("/summary")
async def summary(
    since: datetime,
    until: datetime | None = None,
    principal: AdminPrincipal = Depends(require_admin_roles(*READ_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Count decisions and changes in ``[since, until)`` (at most 92 days), in UTC buckets."""
    start = _aware(since, "since")
    assert start is not None
    start = start.astimezone(UTC)
    end = (_aware(until, "until") or datetime.now(UTC)).astimezone(UTC)
    if end <= start or end - start > MAX_SUMMARY_WINDOW:
        raise GovernanceError(422, "INVALID_SUMMARY_WINDOW", max_days=MAX_SUMMARY_WINDOW.days)

    in_window = [
        AuditEvent.organization_id == principal.organization_id,
        AuditEvent.occurred_at >= start,
        AuditEvent.occurred_at < end,
    ]
    decisions = [*in_window, AuditEvent.event_type == "authorization.decision"]
    counts = _decision_counts()

    hourly = end - start <= HOURLY_UP_TO
    unit, step = ("hour", timedelta(hours=1)) if hourly else ("day", timedelta(days=1))
    bucket = func.date_trunc(unit, AuditEvent.occurred_at, "UTC").label("bucket")
    found = {
        row[0].astimezone(UTC): _counts(*row[1:])
        for row in await session.execute(select(bucket, *counts).where(*decisions).group_by(bucket))
    }
    position = start.replace(minute=0, second=0, microsecond=0)
    if not hourly:
        position = position.replace(hour=0)
    series = []
    while position < end:  # quiet hours and days are part of the picture
        series.append({"start": position.isoformat(), **found.get(position, _counts(0, 0, 0))})
        position += step
    totals = {
        key: sum(int(item[key]) for item in found.values())
        for key in ("allowed", "blocked", "review")
    }

    async def ranked(key: Any, name: Any, entity: type[Agent] | type[Tool]) -> list[dict[str, Any]]:
        rows = await session.execute(
            select(key, name, *counts)
            .select_from(AuditEvent)
            .outerjoin(entity, entity.id == key)
            .where(*decisions)
            .group_by(key, name)
            .order_by(func.count().desc(), key)
            .limit(SUMMARY_TOP)
        )
        return [
            {"id": str(row[0]) if row[0] else None, "name": row[1], **_counts(*row[2:])}
            for row in rows
        ]

    agent_count, tool_count = (
        await session.execute(
            select(
                func.count(AuditEvent.agent_id.distinct()),
                func.count(AuditEvent.tool_id.distinct()),
            ).where(*decisions)
        )
    ).one()
    reasons = await session.execute(
        select(AuditEvent.reason_code, func.count())
        .where(*decisions, AuditEvent.outcome != "success")
        .group_by(AuditEvent.reason_code)
        .order_by(func.count().desc(), AuditEvent.reason_code)
    )
    executions = await session.execute(
        select(AuditEvent.outcome, func.count())
        .where(*in_window, AuditEvent.event_type == "tool.execution")
        .group_by(AuditEvent.outcome)
    )
    changes = await session.execute(
        select(AuditEvent.event_type, func.count())
        .where(*in_window, AuditEvent.event_type.in_(REPORTED_CHANGES))
        .group_by(AuditEvent.event_type)
    )
    return {
        "data": {
            "since": start.isoformat(),
            "until": end.isoformat(),
            "bucket": unit,
            "totals": totals,
            "series": series,
            "agent_count": agent_count,
            "agents": await ranked(AuditEvent.agent_id, Agent.name, Agent),
            "tool_count": tool_count,
            "tools": await ranked(AuditEvent.tool_id, Tool.public_name, Tool),
            "reasons": [{"code": code, "count": count} for code, count in reasons],
            "executions": {outcome: count for outcome, count in executions},
            "changes": {event_type: count for event_type, count in changes},
        }
    }
