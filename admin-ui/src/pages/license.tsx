import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";

import { ApiError } from "../api";
import { ErrorBanner, Section } from "../components";
import { useLicense } from "../license";
import { CONTACT, longDate, requestLink } from "../plan";
import { useSession } from "../session";
import type { License } from "../types";

const TITLES: Record<License["mode"], string> = {
  trial: "Trial",
  licensed: "Licensed",
  notice: "Your trial or license has ended",
  personal: "Personal use only, not licensed for business",
};

export function LicensePage() {
  const { license, error } = useLicense();
  if (!license) return error ? <ErrorBanner error={error} /> : <p>Loading…</p>;
  const limit =
    license.mode === "notice"
      ? `${license.personal_limit} from ${longDate(license.pauses_at)}`
      : (license.activation_limit ?? "no limit");
  return (
    <>
      <h1>License</h1>
      <Section title={license.mode === "licensed" ? `Licensed to ${license.customer}` : TITLES[license.mode]}>
        <dl className="facts">
          {license.mode === "licensed" && (
            <>
              <dt>Plan</dt>
              <dd className="plan-name">{license.plan}</dd>
            </>
          )}
          <dt>Active agents</dt>
          <dd data-testid="usage">
            {license.installation_active_agents ?? license.active_agents}
            {license.installation_active_agents === null && " in this organization"} (limit: {limit})
          </dd>
          {license.ends_at && (
            <>
              <dt>{license.mode === "notice" ? "Ended" : "Valid until"}</dt>
              <dd>{longDate(license.ends_at)}</dd>
            </>
          )}
          {license.license_id && (
            <>
              <dt>License ID</dt>
              <dd className="mono">{license.license_id}</dd>
            </>
          )}
        </dl>
        {license.mode === "trial" && !license.ends_at && <p>The 30 days start when you activate your first agent.</p>}
        {license.mode === "trial" && (
          <p>
            After the trial there are 14 days to add a license. Then {license.personal_limit} agents keep running, for
            personal use.
          </p>
        )}
        {license.mode === "notice" && (
          <p>
            Your agents keep running until {longDate(license.pauses_at)}. After that, only {license.personal_limit} do.
            Nothing is deleted, and a license starts the others again at once.
          </p>
        )}
        {license.mode === "personal" && (
          <p>
            Up to {license.personal_limit} active agents are free for personal, non-commercial use. A business needs a
            license for any number of agents.
          </p>
        )}
      </Section>
      {license.paused_agents.length > 0 && <PausedAgents license={license} />}
      {license.can_manage ? (
        <InstallKey license={license} />
      ) : (
        <p className="muted">
          A license covers the whole installation. Only someone who owns every organization in it can install one here,
          or an administrator can on the server.
        </p>
      )}
      <Section title={license.mode === "licensed" ? "Renew or change your plan" : "Get a license"}>
        <p>
          Plans depend only on the number of active agents.{" "}
          <a href="https://aryan-sujay-tech.github.io/zevyx/#plans" target="_blank" rel="noopener noreferrer">
            See plans and prices
          </a>
        </p>
        <p>
          <a className="button primary" href={requestLink(license)}>
            Write an email
          </a>{" "}
          or write to {CONTACT}. You get a key by email and paste it above.
        </p>
        <p className="muted">ZEVYX checks the key on your server. It never sends us your data or your number of agents.</p>
      </Section>
    </>
  );
}

function PausedAgents({ license }: { license: License }) {
  const { call } = useSession();
  const { set } = useLicense();
  const [error, setError] = useState<unknown>(null);
  return (
    <Section title="Paused agents">
      <p>
        These agents are above your limit, so their calls are blocked. Add a license, disable agents you don&apos;t need, or
        choose which ones run.
      </p>
      <table>
        <tbody>
          {license.paused_agents.map((agent) => (
            <tr key={agent.id}>
              <td>
                <Link to={`/agents/${agent.id}`}>{agent.name}</Link>
              </td>
              <td className="number">
                {license.can_manage && (
                  <button
                    type="button"
                    aria-label={`Run ${agent.name} instead of another agent`}
                    onClick={() => {
                      setError(null);
                      call<License>("POST", `/api/v1/agents/${agent.id}/keep-running`)
                        .then((result) => set(result.data))
                        .catch(setError);
                    }}
                  >
                    Run this one instead
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted">The agent you choose replaces one that runs now.</p>
      <ErrorBanner error={error} />
    </Section>
  );
}

function InstallKey({ license }: { license: License }) {
  const { call } = useSession();
  const { set } = useLicense();
  const [key, setKey] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [installed, setInstalled] = useState(false);
  const wouldPause = error instanceof ApiError && error.code === "LICENSE_WOULD_PAUSE_AGENTS";

  async function install(acceptPausing: boolean) {
    setBusy(true);
    setError(null);
    setInstalled(false);
    try {
      set((await call<License>("PUT", "/api/v1/license", { body: { key, accept_pausing: acceptPausing } })).data);
      setKey("");
      setInstalled(true);
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section title={license.mode === "licensed" ? "Install a new key" : "Install your license key"}>
      <form
        className="stack"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          void install(false);
        }}
      >
        <label>
          License key
          <textarea
            required
            rows={5}
            className="mono"
            placeholder="zevyx-..."
            spellCheck={false}
            value={key}
            onChange={(event) => {
              setKey(event.target.value);
              setError(null);
            }}
          />
        </label>
        <div className="row">
          <button type="submit" className="primary" disabled={busy || !key.trim()}>
            Install license
          </button>
          {wouldPause && (
            <button type="button" className="danger" disabled={busy} onClick={() => void install(true)}>
              Install and pause agents
            </button>
          )}
        </div>
        {installed && <p role="status">License installed.</p>}
        <ErrorBanner error={error} />
      </form>
    </Section>
  );
}
