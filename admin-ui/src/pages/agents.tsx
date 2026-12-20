import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { Badge, Empty, ErrorBanner, ReasonAction, Section, Time, useLoad } from "../components";
import { ConnectGuide } from "../connect";
import { can } from "../roles";
import { useLicense } from "../license";
import { useSession } from "../session";
import type { Agent, AgentCredential, Grant, IssuedCredential } from "../types";

export function Agents() {
  const { call, current } = useSession();
  const { license } = useLicense();
  const paused = new Set(license?.paused_agents.map((agent) => agent.id));
  const navigate = useNavigate();
  const { data, error } = useLoad(
    async () => (await call<{ items: Agent[] }>("GET", "/api/v1/agents?limit=200")).data.items,
    [current.organization.id],
  );
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [formError, setFormError] = useState<unknown>(null);

  async function create(event: FormEvent) {
    event.preventDefault();
    setFormError(null);
    try {
      const agent = await call<Agent>("POST", "/api/v1/agents", {
        body: { name, description: description || null },
      });
      navigate(`/agents/${agent.data.id}`);
    } catch (failure) {
      setFormError(failure);
    }
  }

  return (
    <>
      <h1>Agents</h1>
      <ErrorBanner error={error} />
      {!data ? (
        <p>Loading…</p>
      ) : data.length === 0 ? (
        <Empty>No agents yet.</Empty>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Name</th>
              <th>Status</th>
              <th>Created</th>
            </tr>
          </thead>
          <tbody>
            {data.map((agent) => (
              <tr key={agent.id}>
                <td>
                  <Link to={`/agents/${agent.id}`}>{agent.name}</Link>
                </td>
                <td>
                  {paused.has(agent.id) ? <Badge value="paused" /> : <Badge value={agent.status} />}
                </td>
                <td>
                  <Time value={agent.created_at} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {can.manage(current.role) && (
        <Section title="Register an agent">
          <form onSubmit={create} className="stack">
            <label>
              Name
              <input required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />
            </label>
            <label>
              Description
              <input maxLength={1000} value={description} onChange={(e) => setDescription(e.target.value)} />
            </label>
            <button type="submit" className="primary">
              Register (starts pending)
            </button>
            <ErrorBanner error={formError} />
          </form>
        </Section>
      )}
    </>
  );
}

export function AgentDetail() {
  const { id = "" } = useParams();
  const { call, current } = useSession();
  const { license, reload: reloadLicense } = useLicense();
  const paused = license?.paused_agents.some((agent) => agent.id === id) ?? false;
  const { data, error, reload } = useLoad(async () => {
    const [agent, grants] = await Promise.all([
      call<Agent>("GET", `/api/v1/agents/${id}`),
      call<{ items: Grant[] }>("GET", `/api/v1/agents/${id}/grants`),
    ]);
    let credentials: AgentCredential[] = [];
    if (current.role !== "operator") {
      credentials = (await call<{ items: AgentCredential[] }>("GET", `/api/v1/agents/${id}/credentials`)).data.items;
    }
    return { agent: agent.data, grants: grants.data.items, credentials };
  }, [id, current.organization.id]);
  const [issued, setIssued] = useState<IssuedCredential | null>(null);
  const [actionError, setActionError] = useState<unknown>(null);

  if (error) return <ErrorBanner error={error} />;
  if (!data) return <p>Loading…</p>;
  const { agent, grants, credentials } = data;
  const manage = can.manage(current.role);

  async function act(path: string, body?: unknown) {
    setActionError(null);
    try {
      await call("POST", path, { body });
      reload();
      reloadLicense();
    } catch (failure) {
      setActionError(failure);
    }
  }

  return (
    <>
      <p className="crumbs">
        <Link to="/agents">Agents</Link> /
      </p>
      <h1>
        {agent.name} <Badge value={paused ? "paused" : agent.status} />
      </h1>
      {agent.description && <p>{agent.description}</p>}
      <ErrorBanner error={actionError} />
      {manage && agent.status !== "revoked" && (
        <div className="row">
          {(agent.status === "pending" || agent.status === "disabled") && (
            <button type="button" className="primary" onClick={() => act(`/api/v1/agents/${id}/activate`)}>
              Activate
            </button>
          )}
          {agent.status === "active" && (
            <button type="button" className="danger" onClick={() => act(`/api/v1/agents/${id}/disable`)}>
              Disable
            </button>
          )}
          {can.revokeAgent(current.role) && (
            <button type="button" className="danger" onClick={() => act(`/api/v1/agents/${id}/revoke`)}>
              Revoke permanently
            </button>
          )}
        </div>
      )}

      {current.role !== "operator" && (
        <Section
          title="Credentials"
          actions={
            manage &&
            agent.status !== "revoked" && (
              <button
                type="button"
                className="primary"
                onClick={async () => {
                  setActionError(null);
                  try {
                    setIssued((await call<IssuedCredential>("POST", `/api/v1/agents/${id}/credentials`, { body: {} })).data);
                    reload();
                  } catch (failure) {
                    setActionError(failure);
                  }
                }}
              >
                Issue credential
              </button>
            )
          }
        >
          {issued && (
            <div className="once">
              <p>
                <strong>Copy this credential now. It is shown once and cannot be retrieved again.</strong> Configure it in
                the agent as the bearer token for <code>{window.location.origin}/mcp/</code>.
              </p>
              <input readOnly className="mono" value={issued.client_secret} onFocus={(e) => e.target.select()} />
              <ConnectGuide url={`${window.location.origin}/mcp/`} token={issued.client_secret} />
              <div className="row">
                <button type="button" onClick={() => void navigator.clipboard.writeText(issued.client_secret)}>
                  Copy credential
                </button>
                <button type="button" onClick={() => setIssued(null)}>
                  I stored it
                </button>
              </div>
            </div>
          )}
          {credentials.length === 0 ? (
            <Empty>No credentials.</Empty>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Credential</th>
                  <th>Status</th>
                  <th>Expires</th>
                  <th>Last used</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {credentials.map((credential) => (
                  <tr key={credential.id}>
                    <td className="mono">{credential.id.slice(0, 8)}</td>
                    <td>
                      <Badge value={credential.status} />
                    </td>
                    <td>
                      <Time value={credential.revokes_at ?? credential.expires_at} />
                    </td>
                    <td>
                      <Time value={credential.last_used_at} />
                    </td>
                    <td>
                      {manage && credential.status === "active" && (
                        <button
                          type="button"
                          className="danger"
                          onClick={() => act(`/api/v1/agents/${id}/credentials/${credential.id}/revoke`)}
                        >
                          Revoke
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Section>
      )}

      <GrantsSection agentId={id} grants={grants} onChange={reload} />
    </>
  );
}

function GrantsSection({ agentId, grants, onChange }: { agentId: string; grants: Grant[]; onChange: () => void }) {
  const { call, current } = useSession();
  const [form, setForm] = useState({ resource_type: "", effect: "allow", resource_ids: "", reason: "" });
  const [error, setError] = useState<unknown>(null);
  const now = Date.now();

  async function create(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      await call("POST", `/api/v1/agents/${agentId}/grants`, {
        body: {
          permission_code: "tool.invoke",
          resource_type: form.resource_type,
          effect: form.effect,
          resource_ids: form.resource_ids
            .split(",")
            .map((value) => value.trim())
            .filter(Boolean),
          reason: form.reason,
        },
      });
      setForm({ ...form, resource_ids: "", reason: "" });
      onChange();
    } catch (failure) {
      setError(failure);
    }
  }

  return (
    <Section title="Grants (what this agent may access)">
      {grants.length === 0 ? (
        <Empty>No grants: every call is denied (default deny).</Empty>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Effect</th>
              <th>Resource type</th>
              <th>Resources</th>
              <th>Expires</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {grants.map((grant) => {
              const active = !grant.expires_at || new Date(grant.expires_at).getTime() > now;
              return (
                <tr key={grant.id} className={active ? "" : "inactive"}>
                  <td>
                    <Badge value={grant.effect === "allow" ? "success" : "denied"} /> {grant.effect}
                  </td>
                  <td className="mono">{grant.resource_type}</td>
                  <td className="mono">
                    {grant.resource_scope.resource_ids?.join(", ") ?? `${grant.resource_scope.namespace}/…`}
                  </td>
                  <td>{grant.expires_at ? <Time value={grant.expires_at} /> : "never"}</td>
                  <td>
                    {active && can.manage(current.role) && (
                      <ReasonAction
                        label="Revoke"
                        danger
                        onSubmit={async (reason) => {
                          await call("DELETE", `/api/v1/agents/${agentId}/grants/${grant.id}`, { body: { reason } });
                          onChange();
                        }}
                      />
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {can.manage(current.role) && (
        <form onSubmit={create} className="stack">
          <h3>Add a grant</h3>
          <label>
            Effect
            <select value={form.effect} onChange={(e) => setForm({ ...form, effect: e.target.value })}>
              <option value="allow">allow</option>
              <option value="deny">deny (always wins)</option>
            </select>
          </label>
          <label>
            Resource type
            <input required value={form.resource_type} onChange={(e) => setForm({ ...form, resource_type: e.target.value })} />
          </label>
          <label>
            Resource IDs (comma-separated)
            <input required value={form.resource_ids} onChange={(e) => setForm({ ...form, resource_ids: e.target.value })} />
          </label>
          <label>
            Reason
            <input required maxLength={500} value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} />
          </label>
          <button type="submit" className="primary">
            Add grant
          </button>
          <ErrorBanner error={error} />
        </form>
      )}
    </Section>
  );
}
