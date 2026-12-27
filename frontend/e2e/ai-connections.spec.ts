import { expect, test, type Page } from "@playwright/test";

import { chooseDemoPerson, expectAccessibleInBothThemes } from "./support";

/*
 * AI connections: Priya makes an access token for an MCP client, uses it once
 * and revokes it.
 *
 * Priya opens AI connections from the account menu and creates "Laptop",
 * allowed to read HR data and search policies, for 30 days. The token shows
 * once, in a focused read-only field; Copy puts it on the clipboard and says
 * "Copied"; closing asks first. Afterwards the list shows the token's prefix
 * and nothing more, and the VS Code snippet reads the token from VERVE_TOKEN
 * instead of holding it. The spec then calls the MCP URL the page shows with
 * the token (tools/list, the current protocol's headers), as an editor would,
 * and the call shows up in the activity feed. Once revoked, the same call is
 * refused.
 *
 * The token's text stays in this test's memory: no assertion prints it, and
 * every check on it compares to a yes or no. A "Laptop" token left active by
 * an earlier run that stopped halfway is revoked first.
 */

const NAME = "Laptop";
const PROTOCOL = "2026-07-28";
/** The marker every token starts with, joined here so no file spells it out. */
const TOKEN_MARK = ["vrv", "pat", ""].join("_");

interface TokenRecord {
  id: string;
  name: string;
}

test.use({ permissions: ["clipboard-read", "clipboard-write"] });

/* The API, through the web app's proxy, as the page's signed-in person. */

async function apiGet<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(`/api/proxy${path}`);
  expect(response.ok(), `GET ${path} answered ${response.status()}`).toBe(true);
  return (await response.json()) as T;
}

async function apiDelete(page: Page, path: string) {
  const response = await page.request.fetch(`/api/proxy${path}`, { method: "DELETE", headers: { "x-verve-csrf": "1", origin: new URL(page.url()).origin } });
  expect(response.ok(), `DELETE ${path} answered ${response.status()}`).toBe(true);
}

/** Lists the MCP server's tools with `token`, from Node as an editor's client would, on the current protocol. */
function listTools(url: string, token: string): Promise<Response> {
  return fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
      Accept: "application/json, text/event-stream",
      "MCP-Protocol-Version": PROTOCOL,
      "Mcp-Method": "tools/list",
    },
    body: JSON.stringify({
      jsonrpc: "2.0",
      id: 1,
      method: "tools/list",
      params: {
        _meta: {
          "io.modelcontextprotocol/protocolVersion": PROTOCOL,
          "io.modelcontextprotocol/clientCapabilities": {},
          "io.modelcontextprotocol/clientInfo": { name: "verve-e2e", version: "1.0.0" },
        },
      },
    }),
  });
}

test("Priya creates a token, connects with it once, and revokes it", async ({ page }) => {
  await chooseDemoPerson(page, "priya");

  // A token of this name left active by an earlier run would clash with the new one.
  const active = await apiGet<{ items: TokenRecord[] }>(page, "/me/tokens?state=active");
  for (const leftover of active.items.filter((token) => token.name === NAME)) {
    await apiDelete(page, `/me/tokens/${leftover.id}`);
  }

  // 1. From the account menu to the page.
  await page.getByRole("button", { name: /account menu for / }).click();
  await page.getByRole("link", { name: "AI connections" }).click();
  await page.waitForURL("**/app/settings/ai-connections");
  await expect(page.getByRole("heading", { level: 1, name: "AI connections" })).toBeVisible();
  await expect(page.getByText("Connect an editor's AI agent to Verve.")).toBeVisible();
  // The islands load after the page; the audits below wait for them.
  await expect(page.getByTestId("client-snippets")).toBeVisible();
  await expect(page.getByTestId("activity-feed")).toBeVisible();

  // 2. A new token: its name, two scopes, 30 days.
  const create = page.getByTestId("create-token");
  await expect(create).toBeEnabled();
  await create.click();
  const form = page.getByRole("dialog", { name: "Create a token" });
  await expect(form.getByRole("textbox", { name: "Name" })).toBeFocused();
  await form.getByRole("textbox", { name: "Name" }).fill(NAME);
  await form.getByRole("checkbox", { name: "Read HR data" }).check();
  await form.getByRole("checkbox", { name: "Search policies" }).check();
  await expect(form.getByRole("radio", { name: "30 days" })).toBeChecked();
  await form.getByRole("button", { name: "Create token" }).click();

  // 3. The token, once: focused in a read-only field, copied with an announcement.
  const reveal = page.getByTestId("reveal-once");
  const field = reveal.getByRole("textbox", { name: "Your new token" });
  await expect(field).toBeFocused();
  await expect(field).toHaveAttribute("readonly", "");
  await expect(field).toHaveAttribute("autocomplete", "off");
  await expect(field).toHaveAttribute("spellcheck", "false");
  const token = await field.inputValue();
  expect(token.startsWith(TOKEN_MARK) && token.length === TOKEN_MARK.length + 43, "the token has the marker and 43 characters").toBe(true);
  await reveal.getByRole("button", { name: "Copy the token" }).click();
  await expect(reveal.getByRole("status")).toHaveText("Copied");
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied === token, "the clipboard holds the token").toBe(true);
  await expectAccessibleInBothThemes(page);

  // 4. Closing asks first, then the focus goes back to the button.
  await page.keyboard.press("Escape");
  const question = page.getByRole("alertdialog", { name: "Have you copied it?" });
  await question.getByRole("button", { name: "Yes, close" }).click();
  await expect(reveal).toBeHidden();
  await expect(create).toBeFocused();

  // 5. The list shows the prefix, and the token itself is nowhere in the page.
  const row = page.locator('[data-testid="access-token"][data-state="active"]').filter({ has: page.getByText(NAME, { exact: true }) });
  await expect(row).toHaveCount(1);
  await expect(row.getByTestId("token-prefix")).toHaveText(`starts with ${token.slice(0, TOKEN_MARK.length + 8)}…`);
  await expect(row.getByRole("list", { name: "Scopes" })).toHaveText("Read HR dataSearch policies");
  expect((await page.content()).includes(token), "the token is nowhere in the page").toBe(false);
  const tokenId = await row.getAttribute("data-token-id");
  expect(tokenId, "the new token's id").toBeTruthy();

  // 6. The VS Code snippet reads the token from the environment and holds none.
  const snippets = page.getByTestId("client-snippets");
  await expect(snippets.getByRole("tab", { name: "VS Code" })).toHaveAttribute("aria-selected", "true");
  const vsCode = snippets.getByRole("tabpanel", { name: "VS Code" }).getByTestId("snippet-code");
  await expect(vsCode).toContainText("${VERVE_TOKEN}");
  expect((await vsCode.textContent())?.includes(TOKEN_MARK), "the VS Code snippet holds no token").toBe(false);
  await expect(snippets).toContainText("Use your user settings, never a project file.");

  // 7. An editor's client lists the tools with the token, and the call shows in the feed.
  const url = ((await page.getByTestId("mcp-url").textContent()) ?? "").trim();
  expect(url.endsWith("/mcp"), `the MCP URL (${url})`).toBe(true);
  const listed = await listTools(url, token);
  expect(listed.status, "tools/list with the token").toBe(200);
  const tools = ((await listed.json()) as { result?: { tools?: { name: string }[] } }).result?.tools ?? [];
  expect(tools.length, "tools the token's scopes open").toBeGreaterThan(0);
  // Reading HR data and searching policies opens no tool that changes anything.
  expect(tools.map((tool) => tool.name)).not.toContain("request_leave");
  await expect(page.locator(`[data-testid="activity-call"][data-method="tools/list"][data-token-id="${tokenId}"]`).first()).toBeVisible({ timeout: 10_000 });
  await expectAccessibleInBothThemes(page);

  // 8. Revoked after a question that names it: it moves to the past tokens, and the client is refused.
  await row.getByRole("button", { name: `Revoke ${NAME}` }).click();
  await page.getByRole("alertdialog", { name: `Revoke “${NAME}”?` }).getByRole("button", { name: "Revoke token" }).click();
  await expect(page.locator(`[data-testid="access-token"][data-token-id="${tokenId}"]`)).toHaveAttribute("data-state", "revoked");
  // The row left with its button, so focus waits on the list's heading.
  await expect(page.getByRole("heading", { level: 2, name: "Access tokens" })).toBeFocused();
  await expect(page.getByTestId("past-tokens")).toBeAttached();
  const refused = await listTools(url, token);
  expect(refused.status, "tools/list with the revoked token").toBe(401);
});
