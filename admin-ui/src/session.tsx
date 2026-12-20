// Organization context: which tenant the administrator is working in and
// their role there, both taken from the server (GET /api/v1/me).

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { ApiError, createClient, type ApiResult, type RequestOptions } from "./api";
import { useAuth } from "./auth";
import { isRole, type Role } from "./roles";

export interface Organization {
  id: string;
  name: string;
  slug: string;
}

export interface Membership {
  organization: Organization;
  role: Role;
}

interface Me {
  admin_user_id: string;
  email: string | null;
  display_name: string | null;
  gateway_version: string;
  memberships: { organization: Organization; role: string }[];
}

interface SessionState {
  me: Me;
  memberships: Membership[];
  current: Membership;
  selectOrganization: (organizationId: string) => void;
  call: <T>(method: string, path: string, options?: Omit<RequestOptions, "organizationId">) => Promise<ApiResult<T>>;
  download: (path: string, filename: string) => Promise<void>;
}

const SessionContext = createContext<SessionState | null>(null);
const ORG_KEY = "asg.organization";

export function useSession(): SessionState {
  const value = useContext(SessionContext);
  if (!value) throw new Error("useSession outside SessionProvider");
  return value;
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const { getToken, mode, signOut } = useAuth();
  const client = useMemo(() => createClient(getToken), [getToken]);
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(() => window.sessionStorage.getItem(ORG_KEY));

  useEffect(() => {
    client
      .request<Me>("GET", "/api/v1/me")
      .then((result) => setMe(result.data))
      .catch((reason: unknown) => {
        // A built-in session that was ended elsewhere: back to the sign-in form.
        if (mode === "local" && reason instanceof ApiError && reason.status === 401) void signOut();
        else setError(reason instanceof ApiError ? reason.message : "Could not load your profile");
      });
  }, [client, mode, signOut]);

  const memberships = useMemo<Membership[]>(
    () =>
      (me?.memberships ?? [])
        .filter((membership): membership is { organization: Organization; role: Role } => isRole(membership.role))
        .map((membership) => ({ organization: membership.organization, role: membership.role })),
    [me],
  );
  const current = memberships.find((m) => m.organization.id === selected) ?? memberships[0] ?? null;

  const selectOrganization = useCallback((organizationId: string) => {
    window.sessionStorage.setItem(ORG_KEY, organizationId);
    setSelected(organizationId);
  }, []);

  const value = useMemo<SessionState | null>(() => {
    if (!me || !current) return null;
    return {
      me,
      memberships,
      current,
      selectOrganization,
      call: (method, path, options = {}) =>
        client.request(method, path, { ...options, organizationId: current.organization.id }),
      download: (path, filename) => client.download(path, current.organization.id, filename),
    };
  }, [me, memberships, current, selectOrganization, client]);

  if (error) {
    return (
      <main className="centered">
        <h1>Sign-in problem</h1>
        <p className="error">{error}</p>
        <p>The gateway rejected your sign-in. If you were just invited, ask an owner to check your subject; otherwise an administrator should compare the token issuer and audience with the gateway settings (docs/admin-ui.md, Troubleshooting).</p>
      </main>
    );
  }
  if (me && memberships.length === 0) {
    return (
      <main className="centered">
        <h1>No organization</h1>
        <p>You have no active membership. Ask an owner to invite you.</p>
      </main>
    );
  }
  if (!value) return <main className="centered">Loading…</main>;
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
