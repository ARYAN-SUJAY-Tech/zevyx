import { useSearchParams } from "react-router-dom";

import { Logo } from "../brand";
import { DecisionsChart, Legend, RankedTable } from "../charts";
import { Empty, ErrorBanner, Reason, Section, useLoad } from "../components";
import { RANGES, RESULTS, bucketLabel, momentLabel, rangeStart, share, toCsv, total } from "../report";
import { useLicense } from "../license";
import { useSession } from "../session";
import type { Summary } from "../types";

const EXECUTIONS: Record<string, string> = {
  success: "The tool answered",
  failure: "Failed",
  error: "Failed",
  denied: "Refused before it was sent",
  unknown: "Outcome unknown",
};

const CHANGES: Record<string, string> = {
  "tool.version.approved": "Tool versions approved",
  "tool.version.quarantined": "Tools stopped because they changed",
  "tool.version.revoked": "Tool versions revoked",
  "grant.created": "Grants given",
  "grant.revoked": "Grants revoked",
};

function save(text: string, filename: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

function Counted({ rows }: { rows: [string, number][] }) {
  return (
    <dl className="counted">
      {rows.map(([label, count]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{count.toLocaleString("en")}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Reports() {
  const { license } = useLicense();
  const { call, current } = useSession();
  const [params, setParams] = useSearchParams();
  const range = RANGES.find((option) => option.id === params.get("days")) ?? RANGES[1];
  const { data, error, loading } = useLoad(
    async () =>
      (
        await call<Summary>(
          "GET",
          `/api/v1/audit-events/summary?since=${encodeURIComponent(rangeStart(Number(range.id)))}`,
        )
      ).data,
    [current.organization.id, range.id],
    { live: true },
  );

  return (
    <>
      <header className="report-head">
        <div>
          <div className="print-only">
            <Logo />
          </div>
          <h1>Reports</h1>
          {data && (
            <p className="muted">
              <span className="print-only">{current.organization.name}. </span>
              {bucketLabel(data.since, data.bucket, true)} to {momentLabel(data.until)}.
              Counted from the audit trail.
            </p>
          )}
          {license && license.mode !== "licensed" && (
            <p className="print-only">
              {license.mode === "personal" ? "Personal use only, not licensed for business." : "ZEVYX trial."}
            </p>
          )}
        </div>
        <div className="row no-print">
          <div className="segments" role="group" aria-label="Period">
            {RANGES.map((option) => (
              <button
                key={option.id}
                type="button"
                aria-pressed={option.id === range.id}
                onClick={() => setParams({ days: option.id })}
              >
                {option.label}
              </button>
            ))}
          </div>
          <button type="button" disabled={!data || loading} onClick={() => window.print()}>
            Print or save as PDF
          </button>
          <button
            type="button"
            disabled={!data || loading}
            onClick={() => data && save(toCsv(data.series), `zevyx-report-${data.since.slice(0, 10)}-${data.until.slice(0, 10)}.csv`)}
          >
            Download CSV
          </button>
        </div>
      </header>
      <ErrorBanner error={error} />
      {!data ? !error && <p>Loading…</p> : <Body data={data} stale={loading} />}
    </>
  );
}

function Body({ data, stale }: { data: Summary; stale: boolean }) {
  const requests = total(data.totals);
  const changes = Object.entries(CHANGES).flatMap(([type, label]): [string, number][] =>
    data.changes[type] ? [[label, data.changes[type]]] : [],
  );
  const executions = new Map<string, number>();
  for (const [outcome, count] of Object.entries(data.executions)) {
    const label = EXECUTIONS[outcome] ?? outcome;
    executions.set(label, (executions.get(label) ?? 0) + count);
  }
  return (
    <div className={stale ? "report stale" : "report"} aria-busy={stale}>
      <dl className="figures">
        <div>
          <dt>Requests</dt>
          <dd>{requests.toLocaleString("en")}</dd>
        </div>
        {RESULTS.map(({ key, label }) => (
          <div key={key} className={key}>
            <dt>{label}</dt>
            <dd>
              {data.totals[key].toLocaleString("en")} <small>{share(data.totals[key], requests)}</small>
            </dd>
          </div>
        ))}
      </dl>

      <Section title={`Requests per ${data.bucket}`} actions={<Legend />}>
        {requests === 0 ? (
          <Empty>No agent made a request in this period.</Empty>
        ) : (
          <>
            <DecisionsChart series={data.series} unit={data.bucket} />
            <details className="no-print">
              <summary>Show as a table</summary>
              <table>
                <thead>
                  <tr>
                    <th scope="col">{data.bucket === "hour" ? "Hour" : "Day"} (UTC)</th>
                    {RESULTS.map(({ key, label }) => (
                      <th scope="col" className="number" key={key}>
                        {label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {data.series.map((item) => (
                    <tr key={item.start}>
                      <td>{bucketLabel(item.start, data.bucket, true)}</td>
                      {RESULTS.map(({ key }) => (
                        <td className="number" key={key}>
                          {item[key].toLocaleString("en")}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          </>
        )}
      </Section>

      {requests > 0 && (
        <>
          <Section title="Agents">
            <RankedTable
              heading="Agent"
              rows={data.agents.map((row) => ({
                ...row,
                key: row.id ?? "none",
                name: row.name ?? "Unknown agent",
                to: row.id ? `/agents/${row.id}` : undefined,
              }))}
            />
            {data.agent_count > data.agents.length && (
              <p className="muted">
                The {data.agents.length} busiest of {data.agent_count} agents.
              </p>
            )}
          </Section>
          <Section title="Tools">
            <RankedTable
              heading="Tool"
              rows={data.tools.map((row) => ({
                ...row,
                key: row.id ?? "none",
                name: row.name ?? "Names that match no tool",
                to: row.id ? `/tools/${row.id}` : undefined,
              }))}
            />
            {data.tool_count > data.tools.filter((row) => row.id).length && (
<p className="muted">The busiest of {data.tool_count} tools.</p>
            )}
          </Section>
        </>
      )}

      <div className="columns">
        <Section title="Why requests were refused">
          {data.reasons.length === 0 ? (
            <Empty>Nothing was refused.</Empty>
          ) : (
            <table>
              <tbody>
                {data.reasons.map((reason) => (
                  <tr key={reason.code ?? "none"}>
                    <td>{reason.code ? <Reason code={reason.code} /> : "No reason recorded"}</td>
                    <td className="number">{reason.count.toLocaleString("en")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Section>
        <div>
          <Section title="What happened to allowed requests">
            {executions.size === 0 ? <Empty>No results recorded.</Empty> : <Counted rows={[...executions].sort((a, b) => b[1] - a[1])} />}
          </Section>
          <Section title="Changes made">
            {changes.length === 0 ? <Empty>No approvals or grants changed.</Empty> : <Counted rows={changes} />}
          </Section>
        </div>
      </div>
    </div>
  );
}
