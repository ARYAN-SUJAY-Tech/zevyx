import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";

import { ApiError } from "./api";
import { explainReason } from "./reasons";

/** Text that came from an upstream or an agent: always shown as inert data. */
export function Untrusted({ label, children }: { label?: string; children: string | null | undefined }) {
  return (
    <figure className="untrusted">
      <figcaption>{label ?? "Untrusted content from the upstream: review carefully"}</figcaption>
      <pre>{children ?? ""}</pre>
    </figure>
  );
}

export function Json({ value }: { value: unknown }) {
  return <pre className="json">{JSON.stringify(value, null, 2)}</pre>;
}

const TONES: Record<string, string> = {
  active: "good", success: "good", approved: "info", accepted: "info", proposed: "info",
  pending: "warn", disabled: "muted", deprecated: "muted", denied: "bad", failure: "bad",
  error: "bad", unknown: "warn", revoked: "bad", rejected: "bad", quarantined: "bad", paused: "bad",
};

export function Badge({ value }: { value: string | null | undefined }) {
  if (!value) return null;
  return <span className={`badge ${TONES[value] ?? "neutral"}`}>{value}</span>;
}

/** A reason in plain words, with the exact code beneath it. */
export function Reason({ code }: { code: string | null | undefined }) {
  if (!code) return null;
  const text = explainReason(code);
  if (!text) return <span className="mono">{code}</span>;
  return (
    <span className="reason-text">
      {text} <code>{code}</code>
    </span>
  );
}

export function ErrorBanner({ error }: { error: unknown }) {
  if (!error) return null;
  const explained = error instanceof ApiError ? explainReason(error.code) : null;
  const message = explained
    ? `${explained}.`
    : error instanceof ApiError ? error.message : error instanceof Error ? error.message : "Something went wrong";
  return (
    <p className="error" role="alert">
      {message}
    </p>
  );
}

export function Time({ value }: { value: string | null | undefined }) {
  if (!value) return <span className="muted">None</span>;
  const date = new Date(value);
  return <time dateTime={value} title={value}>{date.toLocaleString()}</time>;
}

/** Load data with an explicit reload function and error/loading state. */
export function useLoad<T>(loader: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const load = useCallback(loader, deps);
  const reload = useCallback(() => {
    setLoading(true);
    setError(null);
    load()
      .then(setData)
      .catch(setError)
      .finally(() => setLoading(false));
  }, [load]);
  useEffect(reload, [reload]);
  return { data, error, loading, reload };
}

/**
 * A governed action: every change to the gateway needs a reason, which is
 * written to the audit trail. Click → type reason → confirm.
 */
export function ReasonAction({
  label,
  onSubmit,
  danger = false,
  confirmText,
  disabled = false,
}: {
  label: string;
  onSubmit: (reason: string) => Promise<unknown>;
  danger?: boolean;
  confirmText?: string;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  if (!open) {
    return (
      <button type="button" className={danger ? "danger" : ""} disabled={disabled} onClick={() => setOpen(true)}>
        {label}
      </button>
    );
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await onSubmit(reason.trim());
      setOpen(false);
      setReason("");
    } catch (failure) {
      setError(failure);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="reason" onSubmit={submit}>
      {confirmText && <p className="warn">{confirmText}</p>}
      <label>
        Reason for {label.toLowerCase()} (recorded in the audit trail)
        <input
          autoFocus
          required
          maxLength={500}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
        />
      </label>
      <div className="row">
        <button type="submit" className={danger ? "danger" : "primary"} disabled={busy || !reason.trim()}>
          {busy ? "Working…" : `Confirm ${label.toLowerCase()}`}
        </button>
        <button type="button" onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
      <ErrorBanner error={error} />
    </form>
  );
}

export function Section({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="card">
      <header className="card-head">
        <h2>{title}</h2>
        {actions && <div className="row">{actions}</div>}
      </header>
      {children}
    </section>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="muted empty">{children}</p>;
}

export function shortId(id: string | null | undefined): string {
  return id ? id.slice(0, 8) : "none";
}
