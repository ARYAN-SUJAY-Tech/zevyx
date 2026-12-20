import { useEffect, useRef, useState } from "react";
import { NavLink, Outlet, RouterProvider, createBrowserRouter, useNavigate } from "react-router-dom";

import { useAuth } from "./auth";
import { Logo, ThemeButton } from "./brand";
import { ErrorBanner } from "./components";
import { LicenseNotice, LicenseProvider, PlanLine } from "./license";
import { LocalSignIn } from "./pages/signin";
import { AgentDetail, Agents } from "./pages/agents";
import { Audit } from "./pages/audit";
import { LicensePage } from "./pages/license";
import { Overview } from "./pages/overview";
import { ProposalDetail, Proposals } from "./pages/proposals";
import { Reports } from "./pages/reports";
import { Team } from "./pages/team";
import { ToolDetail, Tools } from "./pages/tools";
import { UpstreamDetail, Upstreams } from "./pages/upstreams";
import { can } from "./roles";
import { SessionProvider, useSession } from "./session";

function Callback() {
  const { completeSignIn } = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState<unknown>(null);
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return; // the code is single-use; StrictMode would run this twice
    started.current = true;
    completeSignIn()
      .then((target) => navigate(target.replace(/^\/admin/, "") || "/", { replace: true }))
      .catch(setError);
  }, [completeSignIn, navigate]);
  return (
    <main className="centered">
      {error ? (
        <>
          <h1>Sign-in failed</h1>
          <ErrorBanner error={error} />
          <a href="/admin/">Try again</a>
        </>
      ) : (
        <p>Signing you in…</p>
      )}
    </main>
  );
}

function SignInGate() {
  const { mode, signedIn, signIn } = useAuth();
  if (!signedIn && mode === "local") return <LocalSignIn />;
  if (!signedIn) {
    return (
      <main className="centered">
        <h1 className="sign-in-title">
          <Logo />
        </h1>
        <p>Sign in to the security gateway for your AI agents with your organization&apos;s identity provider.</p>
        <button type="button" className="primary" onClick={() => void signIn(window.location.pathname)}>
          Sign in
        </button>
      </main>
    );
  }
  return (
    <SessionProvider>
      <LicenseProvider>
        <Layout />
      </LicenseProvider>
    </SessionProvider>
  );
}

function Layout() {
  const { signOut } = useAuth();
  const { memberships, current, selectOrganization, me } = useSession();
  const navigate = useNavigate();
  return (
    <div className="shell">
      <nav className="sidebar" aria-label="Main">
        <Logo />
        <NavLink to="/" end>
          Overview
        </NavLink>
        <NavLink to="/upstreams">Upstreams</NavLink>
        <NavLink to="/proposals">Proposals</NavLink>
        <NavLink to="/tools">Tools</NavLink>
        <NavLink to="/agents">Agents</NavLink>
        <NavLink to="/reports">Reports</NavLink>
        <NavLink to="/audit">Audit</NavLink>
        {can.viewTeam(current.role) && <NavLink to="/team">Team</NavLink>}
        <NavLink to="/license">License</NavLink>
        <p className="version">
          <PlanLine />
          Version {me.gateway_version}
          {/* A plain link: the gateway never looks for updates by itself. */}
          <a href="https://github.com/ARYAN-SUJAY-Tech/zevyx/releases" target="_blank" rel="noopener noreferrer">
            See latest release
          </a>
        </p>
      </nav>
      <div className="main">
        <header className="topbar">
          {memberships.length > 1 ? (
            <select
              aria-label="Organization"
              value={current.organization.id}
              onChange={(event) => {
                selectOrganization(event.target.value);
                navigate("/");
              }}
            >
              {memberships.map((membership) => (
                <option key={membership.organization.id} value={membership.organization.id}>
                  {membership.organization.name}
                </option>
              ))}
            </select>
          ) : (
            <strong>{current.organization.name}</strong>
          )}
          <span className="spacer" />
          <span className="muted">{me.display_name ?? me.email ?? "Administrator"}</span>
          <span className="badge info" data-testid="role">
            {current.role}
          </span>
          <ThemeButton />
          <button
            type="button"
            onClick={() => {
              void signOut().then(() => navigate("/"));
            }}
          >
            Sign out
          </button>
        </header>
        <main className="content">
          <LicenseNotice />
          <Outlet />
        </main>
      </div>
    </div>
  );
}

const router = createBrowserRouter(
  [
    { path: "/callback", element: <Callback /> },
    {
      path: "/",
      element: <SignInGate />,
      children: [
        { index: true, element: <Overview /> },
        { path: "upstreams", element: <Upstreams /> },
        { path: "upstreams/:id", element: <UpstreamDetail /> },
        { path: "proposals", element: <Proposals /> },
        { path: "proposals/:id", element: <ProposalDetail /> },
        { path: "tools", element: <Tools /> },
        { path: "tools/:id", element: <ToolDetail /> },
        { path: "agents", element: <Agents /> },
        { path: "agents/:id", element: <AgentDetail /> },
        { path: "reports", element: <Reports /> },
        { path: "audit", element: <Audit /> },
        { path: "license", element: <LicensePage /> },
        { path: "team", element: <Team /> },
        { path: "*", element: <p>Not found.</p> },
      ],
    },
  ],
  { basename: "/admin" },
);

export function App() {
  return <RouterProvider router={router} />;
}
