import { describe, expect, it, vi } from "vitest";

import { queryKeys } from "@/lib/api/query-keys";
import type { AccessToken } from "@/lib/api/types";
import { ACTIVITY_POLL_MS, CALL_STATUS_LABELS, CALL_STATUS_TONES, latencyText } from "@/lib/settings/activity";
import { activityOptions } from "@/lib/settings/queries";
import {
  DEFAULT_EXPIRY,
  EXPIRY_CHOICES,
  createBody,
  expiryOf,
  nameProblem,
  scopeLabels,
  scopesProblem,
  toolCountText,
  withScope,
} from "@/lib/settings/scopes";
import { TOKEN_VARIABLE, USER_SETTINGS_ONLY, clientSnippets, cursorSnippet, inspectorSnippet, vsCodeSnippet } from "@/lib/settings/snippets";
import {
  ACTIVE_TOKEN_LIMIT,
  activeCountText,
  endedText,
  expiresText,
  formatDay,
  formatMoment,
  lastUsedText,
  splitTokens,
} from "@/lib/settings/tokens";

import { EMPLOYEE_SCOPES, MCP_URL, TOKEN_MARK, accessToken } from "./support";

vi.mock("@/lib/api/client", () => ({ api: { GET: vi.fn() } }));

describe("the token list's words", () => {
  it("keeps working tokens apart from revoked and expired ones, each in the API's order", () => {
    const tokens = [
      accessToken("t3", "Laptop"),
      accessToken("t2", "Old laptop", { state: "revoked", revoked_at: "2026-12-20T04:30:00Z", revoked_reason: "user" }),
      accessToken("t1", "VS Code"),
      accessToken("t0", "Trial", { state: "expired", expires_at: "2026-12-01T04:30:00Z" }),
    ];
    const { active, past } = splitTokens(tokens);
    expect(active.map((token) => token.id)).toEqual(["t3", "t1"]);
    expect(past.map((token) => token.id)).toEqual(["t2", "t0"]);
  });

  it("tells dates in the company's time zone, and when a token was last used", () => {
    expect(formatDay("2027-01-23T04:30:00Z")).toBe("23 Jan 2027");
    // 23:30 UTC is already the next morning in India.
    expect(formatDay("2026-12-23T23:30:00Z")).toBe("24 Dec 2026");
    expect(formatMoment("2026-12-24T04:42:00Z")).toBe("24 Dec 2026, 10:12 am IST");
    expect(formatDay("not a date")).toBe("not a date");
    expect(expiresText(accessToken("t1", "Laptop"))).toBe("Expires 23 Jan 2027");
    expect(lastUsedText(accessToken("t1", "Laptop"))).toBe("Never used yet");
    expect(lastUsedText(accessToken("t1", "Laptop", { last_used_at: "2026-12-24T04:42:00Z" }))).toBe("Last used 24 Dec 2026, 10:12 am IST");
  });

  it("says when and why a past token stopped working", () => {
    const revoked = (reason: AccessToken["revoked_reason"]) =>
      endedText(accessToken("t1", "Laptop", { state: "revoked", revoked_at: "2026-12-20T04:30:00Z", revoked_reason: reason }));
    expect(revoked("user")).toBe("Revoked 20 Dec 2026: you revoked it");
    expect(revoked("admin")).toBe("Revoked 20 Dec 2026: an admin signed you out everywhere");
    expect(revoked("password_change")).toBe("Revoked 20 Dec 2026: the password was changed");
    expect(revoked("deactivated")).toBe("Revoked 20 Dec 2026: the account was deactivated");
    expect(revoked(null)).toBe("Revoked 20 Dec 2026");
    expect(endedText(accessToken("t1", "Laptop", { state: "expired", expires_at: "2026-12-01T04:30:00Z" }))).toBe("Expired 1 Dec 2026");
  });

  it("counts active tokens against the limit of ten", () => {
    expect(ACTIVE_TOKEN_LIMIT).toBe(10);
    expect(activeCountText(3)).toBe("3 of 10 active tokens");
  });
});

describe("what a new token may do", () => {
  it("ticks Read HR data with Make HR changes, and unticks Make HR changes with Read HR data", () => {
    const writing = withScope(new Set(), "hr.write", true);
    expect([...writing].sort()).toEqual(["hr.read", "hr.write"]);
    expect([...withScope(writing, "hr.read", false)]).toEqual([]);
    // Unticking the change scope alone keeps reading.
    expect([...withScope(writing, "hr.write", false)]).toEqual(["hr.read"]);
    expect([...withScope(new Set(["knowledge.read"]), "hr.read", true)].sort()).toEqual(["hr.read", "knowledge.read"]);
  });

  it("names each scope by the connection's label, and counts its tools", () => {
    const labelOf = scopeLabels(EMPLOYEE_SCOPES);
    expect(labelOf("hr.write")).toBe("Make HR changes (you confirm each one)");
    expect(scopeLabels(null)("knowledge.read")).toBe("knowledge.read");
    expect(toolCountText(["search_policies"])).toBe("1 tool");
    expect(toolCountText(["get_person", "list_team"])).toBe("2 tools");
  });

  it("works for 30 days unless 7 or 90 is chosen", () => {
    expect(DEFAULT_EXPIRY).toBe(30);
    expect(EXPIRY_CHOICES.map((choice) => choice.label)).toEqual(["7 days", "30 days", "90 days"]);
    expect(expiryOf("7")).toBe(7);
    expect(expiryOf("90")).toBe(90);
    expect(expiryOf("30")).toBe(30);
    expect(expiryOf("365")).toBe(30);
  });

  it("asks for a name of at most 60 characters and at least one scope", () => {
    expect(nameProblem("  ")).toBe("Name the token after where you will use it, such as “VS Code”.");
    expect(nameProblem("x".repeat(61))).toBe("Keep the name to 60 characters.");
    expect(nameProblem(" Laptop ")).toBeNull();
    expect(scopesProblem(new Set())).toBe("Tick at least one thing the token may do.");
    expect(scopesProblem(new Set(["hr.read"]))).toBeNull();
  });

  it("sends the trimmed name and the scopes in the connection's order", () => {
    const order = EMPLOYEE_SCOPES.map((info) => info.scope);
    expect(createBody(" Laptop ", new Set(["knowledge.read", "hr.read"]), 30, order)).toEqual({ name: "Laptop", scopes: ["hr.read", "knowledge.read"], expires_in_days: 30 });
  });
});

describe("the client snippets", () => {
  it("point VS Code at the MCP URL and read the token from VERVE_TOKEN, never holding one", () => {
    const parsed = JSON.parse(vsCodeSnippet(MCP_URL)) as unknown;
    expect(parsed).toEqual({ mcpServers: { verve: { type: "http", url: MCP_URL, headers: { Authorization: "Bearer ${VERVE_TOKEN}" }, tools: ["*"] } } });
    expect(vsCodeSnippet(MCP_URL)).not.toContain(TOKEN_MARK);
  });

  it("use Cursor's own syntax for the variable", () => {
    expect(JSON.parse(cursorSnippet(MCP_URL))).toEqual({ mcpServers: { verve: { url: MCP_URL, headers: { Authorization: "Bearer ${env:VERVE_TOKEN}" } } } });
  });

  it("give MCP Inspector the current protocol's line first, then the older one's", () => {
    expect(inspectorSnippet(MCP_URL).split("\n")).toEqual([
      `npx @modelcontextprotocol/inspector --server-url ${MCP_URL} --header "Authorization: Bearer $VERVE_TOKEN" --protocol-era modern`,
      `npx @modelcontextprotocol/inspector --server-url ${MCP_URL} --header "Authorization: Bearer $VERVE_TOKEN" --protocol-era legacy`,
    ]);
  });

  it("have a tab per client, each with two steps that keep the token in the variable alone", () => {
    const snippets = clientSnippets(MCP_URL);
    expect(snippets.map((snippet) => snippet.label)).toEqual(["VS Code", "Cursor", "MCP Inspector"]);
    expect(snippets.map((snippet) => snippet.caption)).toEqual(["~/.copilot/mcp-config.json", "~/.cursor/mcp.json", "Terminal, MCP Inspector 2.20 or later"]);
    for (const snippet of snippets) {
      expect(snippet.steps).toHaveLength(2);
      expect(snippet.steps[1]).toContain(TOKEN_VARIABLE);
      expect(snippet.steps[1]).toContain("never in a file");
      expect(snippet.code).not.toContain(TOKEN_MARK);
    }
    expect(USER_SETTINGS_ONLY).toBe("Use your user settings, never a project file.");
  });
});

describe("the activity feed's words", () => {
  it("names every status and gives it a tone", () => {
    expect(Object.keys(CALL_STATUS_LABELS).sort()).toEqual(Object.keys(CALL_STATUS_TONES).sort());
    expect(CALL_STATUS_LABELS.approval_pending).toBe("Waiting in your inbox");
    expect(CALL_STATUS_TONES.denied).toBe("danger");
  });

  it("tells latency in whole milliseconds, grouped the Indian way", () => {
    expect(latencyText(12.4)).toBe("12 ms");
    expect(latencyText(1240)).toBe("1,240 ms");
    expect(latencyText(-3)).toBe("0 ms");
  });

  it("asks again every 5 seconds, and not while the tab is hidden", () => {
    const options = activityOptions();
    expect(ACTIVITY_POLL_MS).toBe(5_000);
    expect(options.queryKey).toEqual(queryKeys.aiConnections.activity());
    expect(options.refetchInterval).toBe(5_000);
    expect(options.refetchIntervalInBackground).toBe(false);
  });
});
