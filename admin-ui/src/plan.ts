// Pure helpers behind the License page and its notices.

import type { License } from "./types";

const DAY = 86_400_000;
export const CONTACT = "aryan.sujay.office@gmail.com";

export function daysLeft(value: string, now = Date.now()): number {
  return Math.max(0, Math.ceil((new Date(value).getTime() - now) / DAY));
}

export function daysUntil(value: string, now = Date.now()): string {
  const days = daysLeft(value, now);
  return days === 1 ? "1 day" : `${days} days`;
}

export function longDate(value: string | null): string {
  if (!value) return "";
  return new Date(value).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
}

export function notice(license: License, now = Date.now()): string | null {
  const paused = license.paused_agents.length;
  if (paused > 0) {
    return `${paused === 1 ? "1 agent is" : `${paused} agents are`} paused, and their calls are blocked: your plan allows ${license.agent_limit} active agents.`;
  }
  if (license.mode === "notice") {
    return `Your trial or license has ended. From ${longDate(license.pauses_at)}, only ${license.personal_limit} agents keep running.`;
  }
  if (license.mode === "licensed" && license.ends_at && daysLeft(license.ends_at, now) <= 14) {
    return `Your license ends in ${daysUntil(license.ends_at, now)}. Ask for a new key to renew it.`;
  }
  if (license.mode === "trial" && license.ends_at && daysLeft(license.ends_at, now) <= 7) {
    return `Your trial ends in ${daysUntil(license.ends_at, now)}.`;
  }
  return null;
}

/** An email the administrator reviews and sends. The console sends nothing. */
export function requestLink(license: License | null): string {
  const renewal = license?.license_id ? `Current license: ${license.license_id}\n` : "";
  const body = `Company name:\nPlan (Starter, Growth or Business):\nNumber of agents:\n${renewal}`;
  return `mailto:${CONTACT}?subject=${encodeURIComponent("ZEVYX license")}&body=${encodeURIComponent(body)}`;
}
