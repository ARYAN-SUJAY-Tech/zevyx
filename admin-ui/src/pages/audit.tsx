import { Fragment, useEffect, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { Badge, Empty, ErrorBanner, Json, Reason, Time } from "../components";
import { can } from "../roles";
import { useSession } from "../session";
import type { AuditEvent, Page } from "../types";

const FILTERS = ["event_type", "outcome", "correlation_id", "agent_id", "tool_id"] as const;

export function Audit() {
  const { call, current, download } = useSession();
  const [params, setParams] = useSearchParams();
  const [items, setItems] = useState<AuditEvent[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const query = params.toString();

  async function load(after: string | null) {
    setLoading(true);
    setError(null);
    const search = new URLSearchParams(query);
    search.set("limit", "50");
    if (after) search.set("cursor", after);
    try {
      const page = (await call<Page<AuditEvent>>("GET", `/api/v1/audit-events?${search}`)).data;
      setItems((previous) => (after ? [...previous, ...page.items] : page.items));
      setCursor(page.next_cursor);
    } catch (failure) {
      setError(failure);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    setDraft(Object.fromEntries(FILTERS.map((name) => [name, params.get(name) ?? ""])));
    void load(null);
  }, [query, current.organization.id]);

  function apply(event: FormEvent) {
    event.preventDefault();
    const next: Record<string, string> = {};
    for (const [key, value] of Object.entries(draft)) if (value.trim()) next[key] = value.trim();
    setParams(next);
  }

  const [since, setSince] = useState(() => new Date(Date.now() - 7 * 86_400_000).toISOString().slice(0, 10));
  const [exportError, setExportError] = useState<unknown>(null);
  async function exportEvents(format: "csv" | "ndjson") {
    setExportError(null);
    try {
      const start = new Date(`${since}T00:00:00Z`).toISOString();
      await download(`/api/v1/audit-events/export?format=${format}&since=${encodeURIComponent(start)}`, `audit-${since}.${format}`);
    } catch (failure) {
      setExportError(failure);
    }
  }

  return (
    <>
      <h1>Audit trail</h1>
      <p className="muted">
        Every authorization decision, dispatch, outcome and governance change, append-only. Click a correlation ID to
        see one tool call end to end.
      </p>
      <form className="filters" onSubmit={apply}>
        {FILTERS.map((name) => (
          <label key={name}>
            {name.replace("_", " ")}
            <input
              value={draft[name] ?? ""}
              placeholder={name === "event_type" ? "e.g. tool. or authorization.decision" : ""}
              onChange={(e) => setDraft({ ...draft, [name]: e.target.value })}
            />
          </label>
        ))}
        <div className="row">
          <button type="submit" className="primary">
            Search
          </button>
          <button type="button" onClick={() => setParams({})}>
            Clear
          </button>
        </div>
      </form>
      {can.exportAudit(current.role) && (
        <div className="row export">
          <label className="inline">
            Export since
            <input type="date" value={since} onChange={(e) => setSince(e.target.value)} />
          </label>
          <button type="button" onClick={() => void exportEvents("csv")}>
            Download CSV
          </button>
          <button type="button" onClick={() => void exportEvents("ndjson")}>
            Download NDJSON
          </button>
          <span className="muted">CSV opens in a spreadsheet. NDJSON is for log systems.</span>
          <ErrorBanner error={exportError} />
        </div>
      )}
      <ErrorBanner error={error} />
      {items.length === 0 && !loading ? (
        <Empty>No events match.</Empty>
      ) : (
        <table className="audit">
          <thead>
            <tr>
              <th>When</th>
              <th>Event</th>
              <th>Outcome</th>
              <th>Reason</th>
              <th>Actor</th>
              <th>Correlation</th>
            </tr>
          </thead>
          <tbody>
            {items.map((event) => (
              <Fragment key={event.id}>
                <tr onClick={() => setOpen(open === event.id ? null : event.id)} className="clickable">
                  <td>
                    <Time value={event.occurred_at} />
                  </td>
                  <td className="mono">{event.event_type}</td>
                  <td>
                    <Badge value={event.outcome} />
                  </td>
                  <td>
                    <Reason code={event.reason_code} />
                  </td>
                  <td>{event.actor_type}</td>
                  <td className="mono">
                    <Link to={`/audit?correlation_id=${event.correlation_id}`} onClick={(e) => e.stopPropagation()}>
                      {event.correlation_id.slice(0, 8)}
                    </Link>
                  </td>
                </tr>
                {open === event.id && (
                  <tr className="expanded">
                    <td colSpan={6}>
                      <dl className="facts">
                        {event.agent_id && (
                          <>
                            <dt>Agent</dt>
                            <dd>
                              <Link to={`/agents/${event.agent_id}`}>{event.agent_id}</Link>
                            </dd>
                          </>
                        )}
                        {event.tool_id && (
                          <>
                            <dt>Tool</dt>
                            <dd>
                              <Link to={`/tools/${event.tool_id}`}>{event.tool_id}</Link>
                            </dd>
                          </>
                        )}
                        {typeof event.metadata["requested_tool"] === "string" && (
                          <>
                            <dt>Requested tool</dt>
                            <dd className="mono">{event.metadata["requested_tool"]}</dd>
                          </>
                        )}
                        {event.resource_type && (
                          <>
                            <dt>Resource type</dt>
                            <dd>{event.resource_type}</dd>
                          </>
                        )}
                      </dl>
                      <Json value={event.metadata} />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      )}
      {cursor && (
        <button type="button" onClick={() => void load(cursor)} disabled={loading}>
          {loading ? "Loading…" : "Load more"}
        </button>
      )}
    </>
  );
}
