import { focusManager } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";

import ActivityFeed from "@/components/settings/activity-feed";
import ClientSnippets from "@/components/settings/client-snippets";
import CopyValue from "@/components/settings/copy-value";
import { getQueryClient } from "@/lib/query-client";
import { cursorSnippet, inspectorSnippet, vsCodeSnippet } from "@/lib/settings/snippets";

import { MCP_URL, TOKEN_MARK, answer, mcpCall, problem } from "./support";

const api = vi.hoisted(() => ({ GET: vi.fn() }));
vi.mock("@/lib/api/client", () => ({ api }));
vi.mock("@/lib/auth/sign-in-redirect", () => ({ redirectToSignIn: vi.fn(), signInUrl: (path: string) => `/login?next=${encodeURIComponent(path)}` }));

let writeText: Mock<(text: string) => Promise<void>>;

beforeEach(() => {
  api.GET.mockReset();
  getQueryClient().clear();
  writeText = vi.fn(() => Promise.resolve());
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
});

afterEach(() => {
  Reflect.deleteProperty(navigator, "clipboard");
  focusManager.setFocused(undefined);
  vi.useRealTimers();
});

describe("the client snippets", () => {
  it("opens on VS Code: the user file, its text with the variable and no token, the steps and the warning", () => {
    render(<ClientSnippets url={MCP_URL} />);
    const tabs = screen.getByRole("tablist", { name: "MCP clients" });
    expect(within(tabs).getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["VS Code", "Cursor", "MCP Inspector"]);
    expect(within(tabs).getByRole("tab", { name: "VS Code" }).getAttribute("aria-selected")).toBe("true");

    const panel = screen.getByRole("tabpanel", { name: "VS Code" });
    const code = within(panel).getByTestId("snippet-code");
    expect(code.tagName).toBe("PRE");
    expect(code.textContent).toBe(vsCodeSnippet(MCP_URL));
    expect(code.textContent).toContain("${VERVE_TOKEN}");
    expect(code.textContent).not.toContain(TOKEN_MARK);
    expect(panel.querySelector("figcaption")?.textContent).toBe("~/.copilot/mcp-config.json");
    expect(within(panel).getAllByRole("listitem")).toHaveLength(2);
    expect(panel.textContent).toContain("The token lives only in that variable, never in a file.");
    expect(panel.textContent).toContain("Use your user settings, never a project file.");
  });

  it("copies the tab's snippet and announces it", async () => {
    render(<ClientSnippets url={MCP_URL} />);
    fireEvent.click(screen.getByRole("button", { name: "Copy the VS Code snippet" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Copied"));
    expect(writeText).toHaveBeenCalledWith(vsCodeSnippet(MCP_URL));
  });

  it("switches to Cursor and MCP Inspector, each with its own text", () => {
    render(<ClientSnippets url={MCP_URL} />);
    fireEvent.mouseDown(screen.getByRole("tab", { name: "Cursor" }), { button: 0 });
    const cursor = screen.getByRole("tabpanel", { name: "Cursor" });
    expect(within(cursor).getByTestId("snippet-code").textContent).toBe(cursorSnippet(MCP_URL));
    expect(cursor.querySelector("figcaption")?.textContent).toBe("~/.cursor/mcp.json");
    expect(cursor.textContent).toContain("Use your user settings, never a project file.");

    fireEvent.mouseDown(screen.getByRole("tab", { name: "MCP Inspector" }), { button: 0 });
    const inspector = screen.getByRole("tabpanel", { name: "MCP Inspector" });
    expect(within(inspector).getByTestId("snippet-code").textContent).toBe(inspectorSnippet(MCP_URL));
    expect(within(inspector).getByTestId("snippet-code").textContent).not.toContain(TOKEN_MARK);
  });
});

describe("a copied value", () => {
  it("copies the MCP URL", async () => {
    render(<CopyValue value={MCP_URL} what="the MCP URL" testId="copy-mcp-url" />);
    fireEvent.click(screen.getByRole("button", { name: "Copy the MCP URL" }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Copied"));
    expect(writeText).toHaveBeenCalledWith(MCP_URL);
  });
});

describe("the activity feed", () => {
  it("tips the MCP Inspector when no call has come in yet", async () => {
    api.GET.mockImplementation(() => answer({ items: [], next_cursor: null }));
    render(<ActivityFeed />);
    const empty = await screen.findByTestId("no-activity");
    expect(empty.textContent).toContain("No calls yet.");
    expect(empty.textContent).toContain("MCP Inspector");
    expect(api.GET).toHaveBeenCalledWith("/me/mcp/activity");
  });

  it("lists each call newest first: when, which token, what was asked, how it went and how long it took", async () => {
    api.GET.mockImplementation(() =>
      answer({
        items: [
          mcpCall("c2", { method: "tools/call", target: "request_leave", status: "approval_pending", latency_ms: 1240, client_name: null }),
          mcpCall("c1", { error_code: null }),
        ],
        next_cursor: null,
      }),
    );
    render(<ActivityFeed />);
    const table = await screen.findByRole("table", { name: "Recent calls from your MCP clients, newest first" });
    expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Time", "Token", "Call", "Status", "Took"]);
    const rows = within(table).getAllByTestId("activity-call");
    expect(rows.map((row) => row.getAttribute("data-method"))).toEqual(["tools/call", "tools/list"]);
    expect(rows[0]!.textContent).toContain("request_leave");
    expect(rows[0]!.textContent).toContain("Waiting in your inbox");
    expect(rows[0]!.textContent).toContain("1,240 ms");
    expect(rows[1]!.textContent).toContain("LaptopMCP Inspector");
    expect(rows[1]!.textContent).toContain("Done");
    expect(rows[1]!.querySelector("time")?.getAttribute("datetime")).toBe("2026-12-24T05:00:00Z");
    expect(screen.getByTestId("activity-feed").textContent).toContain("Updates every 5 seconds while this page is open.");
  });

  it("asks again every 5 seconds while the tab is shown, and stops while it is hidden", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const first = mcpCall("c1");
    const second = mcpCall("c2", { method: "tools/call", target: "search_policies", at: "2026-12-24T05:00:05Z" });
    api.GET.mockImplementationOnce(() => answer({ items: [first], next_cursor: null })).mockImplementation(() => answer({ items: [second, first], next_cursor: null }));
    render(<ActivityFeed />);
    expect(await screen.findAllByTestId("activity-call")).toHaveLength(1);

    await act(() => vi.advanceTimersByTimeAsync(5_000));
    await waitFor(() => expect(screen.getAllByTestId("activity-call")).toHaveLength(2));
    expect(screen.getAllByTestId("activity-call")[0]!.getAttribute("data-method")).toBe("tools/call");
    const reads = api.GET.mock.calls.length;

    act(() => focusManager.setFocused(false));
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    expect(api.GET.mock.calls.length).toBe(reads);

    act(() => focusManager.setFocused(true));
    await waitFor(() => expect(api.GET.mock.calls.length).toBeGreaterThan(reads));
  });

  it("shows the problem with a way to try again", async () => {
    api.GET.mockImplementationOnce(() => problem("internal", 500, "The database did not answer.")).mockImplementation(() => answer({ items: [], next_cursor: null }));
    render(<ActivityFeed />);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("The database did not answer.");
    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("no-activity")).toBeTruthy();
  });
});
