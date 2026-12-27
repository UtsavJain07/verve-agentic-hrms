import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AiConnections } from "@/components/settings/ai-connections";
import { ConnectionCard } from "@/components/settings/connection-card";
import { ActiveTokens, PastTokens } from "@/components/settings/token-list";
import { scopeLabels } from "@/lib/settings/scopes";

import { EMPLOYEE_SCOPES, MCP_URL, TOKEN_MARK, accessToken, answer, connection, madeUpToken, problem } from "./support";

/* The server's view of the API. */
const server = vi.hoisted(() => ({ GET: vi.fn() }));
vi.mock("@/lib/server/page-api", async () => {
  const { settle } = await import("@/lib/api/request");
  return { pageApi: async () => ({ GET: server.GET }), load: (request: Parameters<typeof settle>[0]) => settle(request) };
});
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn(), replace: vi.fn(), push: vi.fn() }) }));

/* The islands load after the page in the browser; here they stand in as markers with the props they were given. */
vi.mock("@/components/settings/create-token-slot", () => ({
  CreateTokenSlot: ({ activeCount, scopes }: { activeCount: number; scopes: unknown[] }) => <div data-testid="create-token-slot" data-active={activeCount} data-scopes={scopes.length} />,
}));
vi.mock("@/components/settings/revoke-slot", () => ({ RevokeSlot: ({ name }: { name: string }) => <button type="button">Revoke {name}</button> }));
vi.mock("@/components/settings/copy-slot", () => ({ CopySlot: ({ what }: { what: string }) => <button type="button">Copy {what}</button> }));
vi.mock("@/components/settings/client-snippets-slot", () => ({ ClientSnippetsSlot: ({ url }: { url: string }) => <div data-testid="client-snippets-slot" data-url={url} /> }));
vi.mock("@/components/settings/activity-slot", () => ({ ActivitySlot: () => <div data-testid="activity-slot" /> }));

const labelOf = scopeLabels(EMPLOYEE_SCOPES);

beforeEach(() => {
  server.GET.mockReset();
});

describe("the token list", () => {
  it("shows each active token's name, prefix, scopes, dates and revoke button, never more than its prefix", () => {
    render(<ActiveTokens tokens={[accessToken("t1", "Laptop", { last_used_at: "2026-12-24T04:42:00Z" })]} labelOf={labelOf} />);
    const row = screen.getByTestId("access-token");
    expect(row.getAttribute("data-state")).toBe("active");
    expect(within(row).getByTestId("token-prefix").textContent).toBe(`starts with ${TOKEN_MARK}Ab3dE5fG…`);
    expect(within(row).getByRole("list", { name: "Scopes" }).textContent).toBe("Read HR dataSearch policies");
    expect(row.textContent).toContain("Expires 23 Jan 2027");
    expect(row.textContent).toContain("Last used 24 Dec 2026, 10:12 am IST");
    expect(within(row).getByText("Active")).toBeTruthy();
    expect(within(row).getByRole("button", { name: "Revoke Laptop" })).toBeTruthy();
  });

  it("says so when no token works", () => {
    render(<ActiveTokens tokens={[]} labelOf={labelOf} />);
    expect(screen.getByTestId("no-tokens").textContent).toContain("No active tokens.");
  });

  it("folds revoked and expired tokens under Past tokens, without revoke buttons", () => {
    const past = [
      accessToken("t2", "Old laptop", { state: "revoked", revoked_at: "2026-12-20T04:30:00Z", revoked_reason: "password_change" }),
      accessToken("t0", "Trial", { state: "expired", expires_at: "2026-12-01T04:30:00Z" }),
    ];
    render(<PastTokens tokens={past} labelOf={labelOf} more />);
    const details = screen.getByTestId("past-tokens") as HTMLDetailsElement;
    expect(details.tagName).toBe("DETAILS");
    expect(details.open).toBe(false);
    expect(details.querySelector("summary")?.textContent).toBe("Past tokens (2)");
    const rows = within(details).getAllByTestId("access-token");
    expect(rows.map((row) => row.getAttribute("data-state"))).toEqual(["revoked", "expired"]);
    expect(rows[0]!.textContent).toContain("Revoked 20 Dec 2026: the password was changed");
    expect(rows[1]!.textContent).toContain("Expired 1 Dec 2026");
    expect(within(details).queryByRole("button", { name: /Revoke/ })).toBeNull();
    expect(details.textContent).toContain("Only your latest tokens are listed here.");
  });

  it("shows nothing for past tokens when there are none", () => {
    const { container } = render(<PastTokens tokens={[]} labelOf={labelOf} more={false} />);
    expect(container.innerHTML).toBe("");
  });
});

describe("the connection card", () => {
  it("shows the MCP URL with its Copy button, the limits and the protocol versions", () => {
    render(<ConnectionCard connection={connection()} />);
    const card = screen.getByRole("region", { name: "Connection" });
    expect(within(card).getByTestId("mcp-url").textContent).toBe(MCP_URL);
    expect(within(card).getByRole("button", { name: "Copy the MCP URL" })).toBeTruthy();
    expect(card.textContent).toContain("60 calls a minute, 1,000 a day");
    expect(card.textContent).toContain("2026-07-28, 2025-11-25, 2025-06-18");
  });
});

describe("the AI connections page's content", () => {
  function serve(tokens: unknown, mcp: unknown = answer(connection())) {
    server.GET.mockImplementation((path: string) => (path === "/me/tokens" ? tokens : path === "/me/mcp" ? mcp : problem("not-found", 404)));
  }

  it("reads the tokens and the connection on the server, and renders both", async () => {
    const leftover = madeUpToken();
    serve(
      answer({
        items: [accessToken("t3", "Laptop"), accessToken("t1", "VS Code"), accessToken("t0", "Trial", { state: "expired", expires_at: "2026-12-01T04:30:00Z" })],
        next_cursor: null,
      }),
    );
    render(await AiConnections());

    expect(server.GET.mock.calls.map(([path]) => path).sort()).toEqual(["/me/mcp", "/me/tokens"]);
    const tokens = screen.getByRole("region", { name: "Access tokens" });
    expect(tokens.textContent).toContain("2 of 10 active tokens. A token is shown once, when you create it.");
    expect(within(tokens).getByRole("list", { name: "Active tokens" }).children).toHaveLength(2);
    expect(within(tokens).getByTestId("past-tokens").querySelector("summary")?.textContent).toBe("Past tokens (1)");
    expect(within(tokens).queryByText("Only your latest tokens are listed here.")).toBeNull();
    const slot = within(tokens).getByTestId("create-token-slot");
    expect(slot.getAttribute("data-active")).toBe("2");
    expect(slot.getAttribute("data-scopes")).toBe("6");

    expect(screen.getByRole("region", { name: "Connection" })).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Connect a client" })).getByTestId("client-snippets-slot").getAttribute("data-url")).toBe(MCP_URL);
    expect(within(screen.getByRole("region", { name: "Activity" })).getByTestId("activity-slot")).toBeTruthy();
    // Only prefixes reach the page, never a token's text.
    expect(document.body.textContent).not.toContain(leftover);
    expect(document.body.textContent?.split(TOKEN_MARK).slice(1).every((rest) => rest.startsWith("Ab3dE5fG…"))).toBe(true);
  });

  it("says when older tokens are not listed", async () => {
    serve(answer({ items: [accessToken("t0", "Trial", { state: "revoked", revoked_at: "2026-12-01T04:30:00Z", revoked_reason: "user" })], next_cursor: "c2" }));
    render(await AiConnections());
    const past = screen.getByTestId("past-tokens") as HTMLDetailsElement;
    fireEvent.click(past.querySelector("summary")!);
    expect(within(past).getByText("Only your latest tokens are listed here.")).toBeTruthy();
    expect(screen.getByTestId("no-tokens")).toBeTruthy();
  });

  it("shows the problem instead when either read fails", async () => {
    serve(answer({ items: [], next_cursor: null }), problem("internal", 500));
    render(await AiConnections());
    expect(screen.queryByRole("region", { name: "Access tokens" })).toBeNull();
    expect(screen.getByRole("button", { name: /Try again/ })).toBeTruthy();

    serve(problem("forbidden", 403));
    render(await AiConnections());
    expect(screen.getByRole("link", { name: "Back to the Command Center" })).toBeTruthy();
  });
});
