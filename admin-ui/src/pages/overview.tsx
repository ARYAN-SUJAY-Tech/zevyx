import { Link } from "react-router-dom";

import { Badge, Empty, ErrorBanner, Section, Time, useLoad, Reason } from "../components";
import { DecisionsChart, Legend } from "../charts";
import { rangeStart, total } from "../report";
import { useSession } from "../session";
import type { AuditEvent, Page, Proposal, Summary, Tool, Upstream } from "../types";

export function Overview() {
  const { call, current } = useSession();
  const { data, error } = useLoad(async () => {
    const [upstreams, tools, pending, recent, quarantined, unknown, week] = await Promise.all([
      call<Page<Upstream>>("GET", "/api/v1/upstream-servers"),
      call<Page<Tool>>("GET", "/api/v1/tools"),
      call<Page<Proposal>>("GET", "/api/v1/tool-proposals?status=pending"),
      call<Page<AuditEvent>>("GET", "/api/v1/audit-events?limit=12"),
      call<Page<AuditEvent>>("GET", "/api/v1/audit-events?event_type=tool.version.quarantined&limit=50"),
      call<Page<AuditEvent>>("GET", "/api/v1/audit-events?event_type=tool.execution&outcome=unknown&limit=5"),
      call<Summary>("GET", `/api/v1/audit-events/summary?since=${encodeURIComponent(rangeStart(7))}`),
    ]);
    return {
      upstreams: upstreams.data.items,
      tools: tools.data.items,
      pending: pending.data.items,
      recent: recent.data.items,
      // Once another version is live, the alert is over. The audit trail keeps it.
      quarantined: quarantined.data.items.filter((event) => {
        const tool = tools.data.items.find((item) => item.id === event.tool_id);
        return !tool || tool.active_version_id === event.tool_version_id;
      }),
      unknown: unknown.data.items,
      week: week.data,
    };
  }, [current.organization.id], { live: true });

  if (error) return <ErrorBanner error={error} />;
  if (!data) return <p>Loading…</p>;
  const activeTools = data.tools.filter((tool) => tool.status === "active").length;
  return (
    <>
      <h1>{current.organization.name}</h1>
      <div className="stats">
        <Link to="/upstreams" className="stat">
          <strong>{data.upstreams.filter((u) => u.status === "active").length}</strong>
          <span>active upstreams</span>
        </Link>
        <Link to="/tools" className="stat">
          <strong>{activeTools}</strong>
          <span>active tools</span>
        </Link>
        <Link to="/proposals" className={`stat ${data.pending.length ? "attention" : ""}`}>
          <strong>{data.pending.length}</strong>
          <span>proposals to review</span>
        </Link>
        <Link to="/audit?event_type=tool.version.quarantined" className={`stat ${data.quarantined.length ? "alarm" : ""}`}>
          <strong>{data.quarantined.length}</strong>
          <span>tools blocked by a change</span>
        </Link>
        <Link to="/audit?event_type=tool.execution&outcome=unknown" className={`stat ${data.unknown.length ? "attention" : ""}`}>
          <strong>{data.unknown.length}</strong>
          <span>outcome-unknown calls</span>
        </Link>
      </div>

      {data.quarantined.length > 0 && (
        <Section title="Quarantined tool versions">
          <p className="warn">
            An upstream changed or removed an approved tool. Calls to it are blocked until a new version is reviewed
            and approved.
          </p>
          <ul>
            {data.quarantined.map((event) => (
              <li key={event.id}>
                <Time value={event.occurred_at} />: <Reason code={event.reason_code ?? "quarantined"} />{" "}
                {event.tool_id && <Link to={`/tools/${event.tool_id}`}>open tool</Link>}
              </li>
            ))}
          </ul>
        </Section>
      )}

      {total(data.week.totals) > 0 && (
        <Section title="Requests in the last 7 days" actions={<Link to="/reports">Open the report →</Link>}>
          <Legend />
          <DecisionsChart series={data.week.series} unit={data.week.bucket} />
        </Section>
      )}

      <Section title="Recent activity" actions={<Link to="/audit">Full audit trail →</Link>}>
        {data.recent.length === 0 ? (
          <Empty>No activity yet. Start by registering an upstream server.</Empty>
        ) : (
          <table>
            <thead>
              <tr>
                <th>When</th>
                <th>Event</th>
                <th>Outcome</th>
                <th>Reason</th>
              </tr>
            </thead>
            <tbody>
              {data.recent.map((event) => (
                <tr key={event.id}>
                  <td>
                    <Time value={event.occurred_at} />
                  </td>
                  <td>
                    <Link to={`/audit?correlation_id=${event.correlation_id}`}>{event.event_type}</Link>
                  </td>
                  <td>
                    <Badge value={event.outcome} />
                  </td>
                  <td>
                    <Reason code={event.reason_code} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>
    </>
  );
}
