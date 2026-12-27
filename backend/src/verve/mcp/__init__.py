"""Verve's MCP server: the HR tools, resources and prompts for editors and other MCP clients.

A client connects to `POST /mcp` with a personal access token, and acts as the person who created
the token, within the token's scopes; every change waits for that person's confirmation. The
package is reached only through the application (`main.py`), the memory probe, tests and evals;
the approvals module reaches it through the `McpActionExecutor` protocol on `app.state.mcp`.
"""
