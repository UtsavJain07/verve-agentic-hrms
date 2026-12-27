import type { AccessToken, AccessTokenState, TokenRevokedReason } from "@/lib/api/types";

/*
 * Personal access tokens as the AI connections page shows them: active ones
 * in the list, revoked and expired ones folded under "Past tokens", and each
 * one's dates in plain words. The token's text is never here: the API sends
 * it once, at creation, and only the reveal dialog holds it.
 */

/** The tokens that still work, and the ones that no longer do (revoked or expired), each newest first as the API lists them. */
export function splitTokens(tokens: readonly AccessToken[]): { active: AccessToken[]; past: AccessToken[] } {
  return {
    active: tokens.filter((token) => token.state === "active"),
    past: tokens.filter((token) => token.state !== "active"),
  };
}

export const TOKEN_STATE_LABELS: Record<AccessTokenState, string> = {
  active: "Active",
  expired: "Expired",
  revoked: "Revoked",
};

export const TOKEN_STATE_TONES: Record<AccessTokenState, "success" | "neutral"> = {
  active: "success",
  expired: "neutral",
  revoked: "neutral",
};

/** Why a token stopped working, as its owner reads it. */
export const REVOKED_REASON_TEXT: Record<TokenRevokedReason, string> = {
  user: "you revoked it",
  admin: "an admin signed you out everywhere",
  deactivated: "the account was deactivated",
  password_change: "the password was changed",
  expired: "it expired",
};

/* Server-rendered dates use the company's time zone: the offices are all in India. */
const COMPANY_DAY = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeZone: "Asia/Kolkata" });
const COMPANY_TIME = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata" });

/** "23 Jan 2027", the day in the company's time zone. */
export function formatDay(instant: string): string {
  const time = Date.parse(instant);
  return Number.isNaN(time) ? instant : COMPANY_DAY.format(time);
}

/** "24 Dec 2026, 10:12 am IST". */
export function formatMoment(instant: string): string {
  const time = Date.parse(instant);
  return Number.isNaN(time) ? instant : `${COMPANY_TIME.format(time)} IST`;
}

/** "Expires 23 Jan 2027". */
export function expiresText(token: Pick<AccessToken, "expires_at">): string {
  return `Expires ${formatDay(token.expires_at)}`;
}

/** "Last used 24 Dec 2026, 10:12 am IST", or "Never used yet". */
export function lastUsedText(token: Pick<AccessToken, "last_used_at">): string {
  return token.last_used_at ? `Last used ${formatMoment(token.last_used_at)}` : "Never used yet";
}

/** "Revoked 24 Dec 2026: you revoked it" or "Expired 23 Jan 2027": when and why a past token stopped working. */
export function endedText(token: Pick<AccessToken, "state" | "expires_at" | "revoked_at" | "revoked_reason">): string {
  if (token.state === "revoked") {
    const when = token.revoked_at ? ` ${formatDay(token.revoked_at)}` : "";
    const why = token.revoked_reason && token.revoked_reason !== "expired" ? `: ${REVOKED_REASON_TEXT[token.revoked_reason]}` : "";
    return `Revoked${when}${why}`;
  }
  return `Expired ${formatDay(token.expires_at)}`;
}

/** The "Access tokens" heading, where focus goes when a revoked token's row leaves the list. */
export const TOKENS_HEADING_ID = "tokens-heading";

/** At most this many tokens work at once, for one person (the API refuses an eleventh). */
export const ACTIVE_TOKEN_LIMIT = 10;

/** "3 of 10 active tokens". */
export function activeCountText(active: number): string {
  return `${active} of ${ACTIVE_TOKEN_LIMIT} active tokens`;
}
