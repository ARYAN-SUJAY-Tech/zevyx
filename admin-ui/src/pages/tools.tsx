import { useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { Badge, Empty, ErrorBanner, Json, ReasonAction, Section, Time, Untrusted, useLoad, Reason } from "../components";
import { can } from "../roles";
import { useSession } from "../session";
import type { Agent, DryRun, Page, Tool, Version } from "../types";
import { Diff } from "./proposals";

export function Tools() {
  const { call, current } = useSession();
  const { data, error } = useLoad(
    async () => (await call<Page<Tool>>("GET", "/api/v1/tools")).data.items,
    [current.organization.id],
  );
  return (
    <>
      <h1>Tools</h1>
      <p className="muted">
        Tools are created from reviewed proposals (see <Link to="/proposals">Proposals</Link>). Only a version in state{" "}
        <Badge value="active" /> ever executes.
      </p>
      <ErrorBanner error={error} />
      {!data ? (
        <p>Loading…</p>
      ) : data.length === 0 ? (
        <Empty>No tools yet.</Empty>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Public name</th>
              <th>Upstream tool</th>
              <th>Status</th>
              <th>Risk</th>
            </tr>
          </thead>
          <tbody>
            {data.map((tool) => (
              <tr key={tool.id}>
                <td>
                  <Link to={`/tools/${tool.id}`}>{tool.public_name}</Link>
                </td>
                <td className="mono">{tool.upstream_name}</td>
                <td>
                  <Badge value={tool.status} />
                </td>
                <td>{tool.risk_class}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export function ToolDetail() {
  const { id = "" } = useParams();
  const { call, current } = useSession();
  const { data, error, reload } = useLoad(async () => {
    const [tool, versions] = await Promise.all([
      call<Tool>("GET", `/api/v1/tools/${id}`),
      call<Page<Version>>("GET", `/api/v1/tools/${id}/versions`),
    ]);
    return { tool: tool.data, versions: versions.data.items };
  }, [id, current.organization.id]);
  const [open, setOpen] = useState<string | null>(useSearchParams()[0].get("review"));

  if (error) return <ErrorBanner error={error} />;
  if (!data) return <p>Loading…</p>;
  const { tool, versions } = data;
  const quarantined = versions.some((version) => version.state === "quarantined" && version.id === tool.active_version_id);

  return (
    <>
      <p className="crumbs">
        <Link to="/tools">Tools</Link> /
      </p>
      <h1>
        {tool.public_name} <Badge value={tool.status} />
      </h1>
      {quarantined && (
        <p className="error" role="alert">
          The active version is quarantined: the upstream changed this tool. Calls are blocked until a new version is
          reviewed, approved and activated.
        </p>
      )}
      <dl className="facts">
        <dt>Upstream tool</dt>
        <dd className="mono">{tool.upstream_name}</dd>
        <dt>Risk class</dt>
        <dd>{tool.risk_class}</dd>
        <dt>Timeout</dt>
        <dd>{tool.timeout_ms} ms</dd>
      </dl>
      <div className="row">
        {can.approve(current.role) && tool.status === "active" && (
          <ReasonAction
            label="Disable tool"
            danger
            onSubmit={async (reason) => {
              await call("POST", `/api/v1/tools/${id}/disable`, { body: { reason }, ifMatch: tool.revision });
              reload();
            }}
          />
        )}
        {can.approve(current.role) && tool.status !== "active" && tool.active_version_id && (
          <ReasonAction
            label="Enable tool"
            onSubmit={async (reason) => {
              await call("POST", `/api/v1/tools/${id}/enable`, { body: { reason }, ifMatch: tool.revision });
              reload();
            }}
          />
        )}
      </div>

      <Section title="Versions">
        {versions.length === 0 ? (
          <Empty>No versions yet. Accept one of this tool's <Link to="/proposals">proposals</Link>.</Empty>
        ) : (
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>State</th>
                <th>Digest</th>
                <th>Operation → resource</th>
                <th>Created</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {versions.map((version) => (
                <VersionRow
                  key={version.id}
                  tool={tool}
                  version={version}
                  expanded={open === version.id}
                  onToggle={() => setOpen(open === version.id ? null : version.id)}
                  onChange={reload}
                />
              ))}
            </tbody>
          </table>
        )}
      </Section>
      <DryRunSection tool={tool} />
    </>
  );
}

function VersionRow({
  tool,
  version,
  expanded,
  onToggle,
  onChange,
}: {
  tool: Tool;
  version: Version;
  expanded: boolean;
  onToggle: () => void;
  onChange: () => void;
}) {
  const { call, current } = useSession();
  const [reviewed, setReviewed] = useState(false);
  const detail = useLoad(
    async () => (expanded ? (await call<Version>("GET", `/api/v1/tools/${tool.id}/versions/${version.id}`)).data : null),
    [expanded, version.id],
  );
  const mapping = version.configuration.authorization ?? {};
  const base = `/api/v1/tools/${tool.id}/versions/${version.id}`;
  const after = async (promise: Promise<unknown>) => {
    await promise;
    onChange();
  };

  return (
    <>
      <tr>
        <td>{version.version_number}</td>
        <td>
          <Badge value={version.state} /> {version.state_reason && <small className="muted">{version.state_reason}</small>}
        </td>
        <td className="mono">{version.definition_digest ? `${version.definition_digest.slice(0, 12)}…` : "unpinned"}</td>
        <td className="mono">
          {mapping["operation"]} → {mapping["resource_id_pointer"] ?? mapping["resource_id_argument"]}
        </td>
        <td>
          <Time value={version.created_at} />
        </td>
        <td>
          <button type="button" onClick={onToggle}>
            {expanded ? "Hide" : "Review"}
          </button>
        </td>
      </tr>
      {expanded && (
        <tr className="expanded">
          <td colSpan={6}>
            <ErrorBanner error={detail.error} />
            {detail.data && (
              <>
                <Untrusted label="Pinned description (untrusted upstream text)">{detail.data.description}</Untrusted>
                <h4>Changes compared with the active version</h4>
                <Diff entries={detail.data.diff_against_active} />
                <h4>Input schema</h4>
                <Json value={detail.data.input_schema} />
              </>
            )}
            {version.state === "proposed" && (
              <p>Step 2 of 3. Check the definition above, then approve it. Agents can't use it yet.</p>
            )}
            {version.state === "approved" && <p>Step 3 of 3. Activate it to let agents with a grant use it.</p>}
            <div className="row">
              {can.approve(current.role) && version.state === "proposed" && version.definition_digest && (
                <>
                  <label className="inline">
                    <input type="checkbox" checked={reviewed} onChange={(e) => setReviewed(e.target.checked)} />I reviewed
                    definition <code>{version.definition_digest.slice(0, 12)}…</code>
                  </label>
                  <ReasonAction
                    label="Approve"
                    disabled={!reviewed}
                    onSubmit={(reason) =>
                      after(call("POST", `${base}/approve`, { body: { reason, definition_digest: version.definition_digest } }))
                    }
                  />
                </>
              )}
              {can.approve(current.role) && (version.state === "approved" || version.state === "deprecated") && (
                <ReasonAction
                  label={version.state === "deprecated" ? "Roll back to this version" : "Activate"}
                  onSubmit={(reason) => after(call("POST", `${base}/activate`, { body: { reason } }))}
                />
              )}
              {can.manage(current.role) && version.state !== "revoked" && (
                <ReasonAction
                  label="Revoke version"
                  danger
                  confirmText={version.state === "active" ? "This disables the tool." : undefined}
                  onSubmit={(reason) => after(call("POST", `${base}/revoke`, { body: { reason } }))}
                />
              )}
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

function DryRunSection({ tool }: { tool: Tool }) {
  const { call, current } = useSession();
  const agents = useLoad(
    async () => (await call<{ items: Agent[] }>("GET", "/api/v1/agents?limit=200")).data.items,
    [current.organization.id],
  );
  const [agentId, setAgentId] = useState("");
  const [args, setArgs] = useState("{}");
  const [result, setResult] = useState<DryRun | null>(null);
  const [error, setError] = useState<unknown>(null);

  async function run(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setResult(null);
    let parsed: unknown;
    try {
      parsed = JSON.parse(args);
    } catch {
      setError(new Error("Arguments must be valid JSON"));
      return;
    }
    try {
      setResult(
        (await call<DryRun>("POST", `/api/v1/tools/${tool.id}/dry-run`, { body: { agent_id: agentId, arguments: parsed } }))
          .data,
      );
    } catch (failure) {
      setError(failure);
    }
  }

  return (
    <Section title="Dry run">
      <p className="muted">Explains what a call would do, using the real authorization rules. The upstream is never called.</p>
      <form onSubmit={run} className="stack">
        <label>
          Agent
          <select required value={agentId} onChange={(e) => setAgentId(e.target.value)}>
            <option value="">Choose…</option>
            {(agents.data ?? []).map((agent) => (
              <option key={agent.id} value={agent.id}>
                {agent.name} ({agent.status})
              </option>
            ))}
          </select>
        </label>
        <label>
          Arguments (JSON)
          <textarea rows={4} className="mono" value={args} onChange={(e) => setArgs(e.target.value)} />
        </label>
        <button type="submit" className="primary">
          Explain
        </button>
      </form>
      <ErrorBanner error={error} />
      {result && (
        <div className={`verdict ${result.would_dispatch ? "good" : "bad"}`}>
          <strong>{result.would_dispatch ? "Would be dispatched" : "Would not be dispatched"}</strong>
          <dl className="facts">
            <dt>Decision</dt>
            <dd>
              <Badge value={result.allowed ? "success" : "denied"} /> <Reason code={result.reason_code} />
            </dd>
            <dt>Operation</dt>
            <dd className="mono">{result.operation}</dd>
            <dt>Resource</dt>
            <dd className="mono">
              {result.resource_type}: {result.resource_id ?? "none"}
            </dd>
            <dt>Arguments</dt>
            <dd>{result.arguments_valid ? "valid" : result.argument_error}</dd>
            <dt>States</dt>
            <dd>
              agent {result.agent_status}, tool {result.tool_status}, upstream {result.upstream_status}, version{" "}
              {result.version_state}
            </dd>
          </dl>
        </div>
      )}
    </Section>
  );
}
