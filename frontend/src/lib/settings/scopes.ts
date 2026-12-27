import type { AccessTokenCreate, AccessTokenScope, McpScopeInfo } from "@/lib/api/types";

/*
 * What a new token may do, and for how long. The scopes, their labels and the
 * tools each opens come from GET /me/mcp, for the viewer's role; this file
 * holds the rules the create dialog applies to them.
 */

/** Making HR changes needs reading HR data first: every change's preview reads it. */
const NEEDS: Partial<Record<AccessTokenScope, AccessTokenScope>> = { "hr.write": "hr.read" };

/**
 * The scopes ticked after `scope` is ticked or unticked. Ticking "Make HR
 * changes" ticks "Read HR data" too; unticking "Read HR data" unticks
 * "Make HR changes", which cannot work without it.
 */
export function withScope(selected: ReadonlySet<AccessTokenScope>, scope: AccessTokenScope, ticked: boolean): Set<AccessTokenScope> {
  const next = new Set(selected);
  if (ticked) {
    next.add(scope);
    const needed = NEEDS[scope];
    if (needed) {
      next.add(needed);
    }
    return next;
  }
  next.delete(scope);
  for (const [dependent, needed] of Object.entries(NEEDS) as [AccessTokenScope, AccessTokenScope][]) {
    if (needed === scope) {
      next.delete(dependent);
    }
  }
  return next;
}

/** Why a scope's checkbox is disabled: the viewer's role opens no tool in it. */
export const UNAVAILABLE_REASON = "Not open to your role: it has no tools here.";

/** "4 tools" or "1 tool". */
export function toolCountText(tools: readonly string[]): string {
  return `${tools.length} ${tools.length === 1 ? "tool" : "tools"}`;
}

/** Each scope's label, from the connection's list; a scope the list lacks keeps its own name. */
export function scopeLabels(scopes: readonly McpScopeInfo[] | null): (scope: AccessTokenScope) => string {
  const labels = new Map((scopes ?? []).map((info) => [info.scope, info.label]));
  return (scope) => labels.get(scope) ?? scope;
}

/** How long a token works; 30 days unless chosen otherwise. */
export type ExpiryDays = AccessTokenCreate["expires_in_days"];

export const EXPIRY_CHOICES: readonly { value: `${ExpiryDays}`; label: string }[] = [
  { value: "7", label: "7 days" },
  { value: "30", label: "30 days" },
  { value: "90", label: "90 days" },
];

export const DEFAULT_EXPIRY: ExpiryDays = 30;

export function expiryOf(value: string): ExpiryDays {
  return value === "7" ? 7 : value === "90" ? 90 : 30;
}

/** The API's longest name. */
export const NAME_MAX = 60;

/** What is wrong with a token's name, or null when it is fine. */
export function nameProblem(name: string): string | null {
  const trimmed = name.trim();
  if (trimmed.length === 0) {
    return "Name the token after where you will use it, such as “VS Code”.";
  }
  return trimmed.length > NAME_MAX ? `Keep the name to ${NAME_MAX} characters.` : null;
}

/** What is wrong with the chosen scopes, or null when at least one is ticked. */
export function scopesProblem(scopes: ReadonlySet<AccessTokenScope>): string | null {
  return scopes.size === 0 ? "Tick at least one thing the token may do." : null;
}

/** The request body, with the scopes in the connection's order so the same choice always reads the same. */
export function createBody(name: string, scopes: ReadonlySet<AccessTokenScope>, expiry: ExpiryDays, order: readonly AccessTokenScope[]): AccessTokenCreate {
  return { name: name.trim(), scopes: order.filter((scope) => scopes.has(scope)), expires_in_days: expiry };
}
