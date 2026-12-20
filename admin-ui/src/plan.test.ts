import { describe, expect, it } from "vitest";

import { notice, requestLink } from "./plan";
import type { License } from "./types";

const NOW = Date.parse("2027-01-01T00:00:00Z");
const license = (changes: Partial<License>): License => ({
  mode: "licensed", customer: "Acme", plan: "starter", license_id: "lic-1", agent_limit: 10, activation_limit: 10,
  personal_limit: 3, ends_at: "2027-03-01T00:00:00Z", pauses_at: null, active_agents: 1,
  installation_active_agents: 1, paused_agents: [], can_manage: true, ...changes,
});

describe("license notices", () => {
  it("stays quiet while there is nothing to do", () => {
    expect(notice(license({}), NOW)).toBeNull();
    expect(notice(license({ mode: "trial", ends_at: null }), NOW)).toBeNull();
    expect(notice(license({ mode: "personal", ends_at: null }), NOW)).toBeNull();
  });

  it("warns before anything stops, then says what is paused", () => {
    expect(notice(license({ ends_at: "2027-01-02T00:00:00Z" }), NOW)).toContain("ends in 1 day.");
    expect(notice(license({ mode: "trial", ends_at: "2027-01-06T12:00:00Z" }), NOW)).toContain("6 days");
    expect(notice(license({ mode: "notice", pauses_at: "2027-01-10T00:00:00Z" }), NOW)).toContain("10 January 2027");
    const paused = [{ id: "1", name: "bot" }];
    expect(notice(license({ mode: "personal", agent_limit: 3, paused_agents: paused }), NOW)).toContain("1 agent is paused");
  });

  it("prepares a renewal email without sending anything", () => {
    expect(decodeURIComponent(requestLink(license({})))).toContain("Current license: lic-1");
    expect(requestLink(null)).toMatch(/^mailto:/);
  });
});
