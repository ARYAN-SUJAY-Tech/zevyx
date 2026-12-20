// The plan in force, shared by the menu, the notices and the License page.
// The gateway checks license keys itself: nothing here contacts anyone.

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { daysUntil, longDate, notice } from "./plan";
import { useSession } from "./session";
import type { License } from "./types";

interface LicenseState {
  license: License | null;
  error: unknown;
  reload: () => void;
  set: (license: License) => void;
}

const LicenseContext = createContext<LicenseState | null>(null);

export function useLicense(): LicenseState {
  const value = useContext(LicenseContext);
  if (!value) throw new Error("useLicense outside LicenseProvider");
  return value;
}

export function LicenseProvider({ children }: { children: ReactNode }) {
  const { call, current } = useSession();
  const [license, setLicense] = useState<License | null>(null);
  const [error, setError] = useState<unknown>(null);
  const organizationId = current.organization.id;
  const reload = useCallback(() => {
    call<License>("GET", "/api/v1/license")
      .then((result) => {
        setLicense(result.data);
        setError(null);
      })
      .catch(setError);
  }, [organizationId]);
  useEffect(reload, [reload]);
  const value = useMemo(() => ({ license, error, reload, set: setLicense }), [license, error, reload]);
  return <LicenseContext.Provider value={value}>{children}</LicenseContext.Provider>;
}

/** One line at the bottom of the menu. */
export function PlanLine() {
  const { license } = useLicense();
  if (!license) return null;
  if (license.mode === "licensed") return <span>Licensed to {license.customer}</span>;
  if (license.mode === "trial") {
    return <span>{license.ends_at ? `Trial: ${daysUntil(license.ends_at)} left` : "30-day trial"}</span>;
  }
  if (license.mode === "notice") return <span>No license: agents pause on {longDate(license.pauses_at)}</span>;
  return <span>Personal use only, not licensed for business</span>;
}

/** A notice above every page, only when there is something to do. */
export function LicenseNotice() {
  const { license } = useLicense();
  const text = license && notice(license);
  if (!text) return null;
  return (
    <p className="notice" role="status">
      {text} <Link to="/license">Open License</Link>
    </p>
  );
}
