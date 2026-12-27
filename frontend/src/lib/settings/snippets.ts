/*
 * How to connect each MCP client to Verve. Every snippet reads the token from
 * the VERVE_TOKEN environment variable: the token itself never goes into a
 * file, so it cannot be committed or synced by mistake, and the snippets are
 * safe to copy, share and keep.
 */

export type ClientId = "vscode" | "cursor" | "inspector";

export interface ClientSnippet {
  id: ClientId;
  /** The tab's name. */
  label: string;
  /** What the snippet is: a file's contents, or commands to run. */
  caption: string;
  code: string;
  /** Two short steps: where it goes, and where the token lives. */
  steps: readonly [string, string];
}

/** Said on every tab: a project file can be committed with the rest of the code. */
export const USER_SETTINGS_ONLY = "Use your user settings, never a project file.";

/** The variable every snippet reads the token from. */
export const TOKEN_VARIABLE = "VERVE_TOKEN";

/** The header as the client expands it. The braces are the client's own syntax, kept as text here. */
const VS_CODE_HEADER = "Bearer ${VERVE_TOKEN}";
const CURSOR_HEADER = "Bearer ${env:VERVE_TOKEN}";

function json(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

/** VS Code's user file, ~/.copilot/mcp-config.json. */
export function vsCodeSnippet(url: string): string {
  return json({ mcpServers: { verve: { type: "http", url, headers: { Authorization: VS_CODE_HEADER }, tools: ["*"] } } });
}

/** Cursor's user file, ~/.cursor/mcp.json. */
export function cursorSnippet(url: string): string {
  return json({ mcpServers: { verve: { url, headers: { Authorization: CURSOR_HEADER } } } });
}

/** MCP Inspector from the command line: the current protocol first, then the older one. */
export function inspectorSnippet(url: string): string {
  const command = (era: "modern" | "legacy") =>
    `npx @modelcontextprotocol/inspector --server-url ${url} --header "Authorization: Bearer $${TOKEN_VARIABLE}" --protocol-era ${era}`;
  return `${command("modern")}\n${command("legacy")}`;
}

/** The three clients' tabs, for the connection's MCP URL. */
export function clientSnippets(url: string): ClientSnippet[] {
  return [
    {
      id: "vscode",
      label: "VS Code",
      caption: "~/.copilot/mcp-config.json",
      code: vsCodeSnippet(url),
      steps: [
        "Paste this into the user file ~/.copilot/mcp-config.json.",
        `Export ${TOKEN_VARIABLE} with your token in the environment VS Code starts from, then restart VS Code. The token lives only in that variable, never in a file.`,
      ],
    },
    {
      id: "cursor",
      label: "Cursor",
      caption: "~/.cursor/mcp.json",
      code: cursorSnippet(url),
      steps: [
        "Paste this into the user file ~/.cursor/mcp.json.",
        `Export ${TOKEN_VARIABLE} with your token in the shell that starts Cursor, then restart Cursor. The token lives only in that variable, never in a file.`,
      ],
    },
    {
      id: "inspector",
      label: "MCP Inspector",
      caption: "Terminal, MCP Inspector 2.20 or later",
      code: inspectorSnippet(url),
      steps: [
        "Run the first line for the current protocol, or the second for the older one.",
        `Export ${TOKEN_VARIABLE} with your token in that terminal first. The token lives only in that variable, never in a file.`,
      ],
    },
  ];
}
