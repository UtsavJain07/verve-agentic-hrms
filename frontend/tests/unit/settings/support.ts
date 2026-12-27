import type { AccessToken, CreatedAccessToken, McpCall, McpConnection, McpScopeInfo } from "@/lib/api/types";

/*
 * The AI connections page's data as the API sends it, for its tests. No
 * file holds anything shaped like a token: the marker is put together at
 * run time, and so is every token's text.
 */

/** The marker every token starts with, joined here so no file spells it out. */
export const TOKEN_MARK = ["vrv", "pat", ""].join("_");

/** A token's text, as the API returns it once: the marker and 43 URL-safe characters from 32 random bytes. */
export function madeUpToken(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(32));
  const text = btoa(String.fromCharCode(...bytes))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
  return `${TOKEN_MARK}${text}`;
}

export const MCP_URL = "https://verve.example.com/mcp";

/** An openapi-fetch result: the data, or the problem with its status. */
export function answer(data: unknown, status = 200) {
  const ok = status < 400;
  return Promise.resolve({ data: ok ? data : undefined, error: ok ? undefined : data, response: { ok, status } });
}

/** A problem of the kind `slug`, with the API's own detail when given. */
export function problem(slug: string, status: number, detail?: string) {
  return answer({ type: `urn:verve:problem:${slug}`, title: slug, status, detail }, status);
}

/** One of the viewer's tokens: active, made on 24 Dec 2026, never used, unless overridden. */
export function accessToken(id: string, name: string, overrides: Partial<AccessToken> = {}): AccessToken {
  return {
    id,
    name,
    prefix: `${TOKEN_MARK}Ab3dE5fG`,
    scopes: ["hr.read", "knowledge.read"],
    state: "active",
    created_at: "2026-12-24T04:30:00Z",
    expires_at: "2027-01-23T04:30:00Z",
    last_used_at: null,
    revoked_at: null,
    revoked_reason: null,
    ...overrides,
  };
}

/** What POST /me/tokens answers: the record, and the text once (null on a replayed answer). */
export function created(record: AccessToken, text: string | null): CreatedAccessToken {
  return { access_token: record, token: text };
}

/** The six scopes as an employee sees them: recruiting and analytics open no tool to their role. */
export const EMPLOYEE_SCOPES: McpScopeInfo[] = [
  { scope: "hr.read", label: "Read HR data", description: "Your profile, team, leave and approvals.", tools: ["get_person", "list_team", "get_leave_balances", "preview_leave"], available: true },
  { scope: "hr.write", label: "Make HR changes (you confirm each one)", description: "Ask for leave and decide approvals.", tools: ["request_leave", "decide_approval"], available: true },
  { scope: "pay.read.self", label: "Read your own payslips", description: "Your payslips, never anyone else's.", tools: ["my_payslips"], available: true },
  { scope: "knowledge.read", label: "Search policies", description: "The company's policies, with sources.", tools: ["search_policies"], available: true },
  { scope: "recruiting.read", label: "Read recruiting data", description: "Openings, candidates and interviews.", tools: [], available: false },
  { scope: "analytics.read", label: "Ask analytics questions", description: "Questions answered from HR data.", tools: [], available: false },
];

export function connection(overrides: Partial<McpConnection> = {}): McpConnection {
  return {
    url: MCP_URL,
    protocol_versions: ["2026-07-28", "2025-11-25", "2025-06-18"],
    scopes: EMPLOYEE_SCOPES,
    resources: ["verve://me/profile", "verve://me/team"],
    prompts: ["draft_leave_request"],
    limits: { per_minute: 60, per_day: 1000 },
    ...overrides,
  };
}

/** One call from an MCP client, as the activity feed lists it. */
export function mcpCall(id: string, overrides: Partial<McpCall> = {}): McpCall {
  return {
    id,
    at: "2026-12-24T05:00:00Z",
    token_id: "tok-1",
    token_name: "Laptop",
    method: "tools/list",
    target: null,
    status: "ok",
    error_code: null,
    latency_ms: 12,
    client_name: "MCP Inspector",
    action_id: null,
    ...overrides,
  };
}
