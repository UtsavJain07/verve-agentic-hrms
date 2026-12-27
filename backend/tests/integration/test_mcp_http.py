"""The MCP server on a real socket: uvicorn on 127.0.0.1, a free port, and Verve's client by URL.

A token is created through `POST /me/tokens` over HTTP; the client then discovers, lists the
tools, calls a read and makes a change confirmed in its form. A wrong Host, a bad Origin, no token
and a revoked token are refused as they are in process.
"""

import asyncio
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from typing import Final

import httpx
import uvicorn
from fastapi import FastAPI

from testkit import SettingsMaker, bearer
from testkit.databases import Database
from testkit.mcp import READ_WRITE, approve, complete
from testkit.rls import persona_principals
from verve.core.config import AppProfile
from verve.main import create_app
from verve.mcp.client import McpClient
from verve.modules.identity.schemas import Persona

STARTUP_SECONDS: Final = 20.0
CASUAL: Final = {
    "leave_type": "CL",
    "start_date": "2026-10-29",
    "end_date": "2026-10-30",
    "reason": "Family function",
}


def free_port() -> int:
    """Return a port on 127.0.0.1 that nothing listens on right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


@asynccontextmanager
async def serving(app: FastAPI, port: int) -> AsyncIterator[str]:
    """Serve `app` with uvicorn on 127.0.0.1:`port`; yield its base URL."""
    config = uvicorn.Config(
        app, host="127.0.0.1", port=port, lifespan="on", log_config=None, log_level="warning"
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(STARTUP_SECONDS):
            while not server.started:
                if task.done():
                    task.result()
                await asyncio.sleep(0.05)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


async def test_a_client_connects_over_http_with_a_token_made_over_http(
    make_settings: SettingsMaker, company: Database, anchor: date
) -> None:
    port = free_port()
    app = create_app(
        make_settings(
            app_profile=AppProfile.TEST,
            app_anchor_date=anchor,
            database_url=company.app_url,
            public_api_url=f"http://127.0.0.1:{port}",
        )
    )
    arjun = persona_principals(company.owner_url)[Persona.ARJUN]

    async with serving(app, port) as base, httpx.AsyncClient(base_url=base) as http:
        signed_in = bearer(app, arjun)
        created = await http.post(
            "/api/v1/me/tokens",
            json={"name": "Editor", "scopes": list(READ_WRITE), "expires_in_days": 30},
            headers=signed_in,
        )
        assert created.status_code == 201, created.text
        token = created.json()["token"]
        token_id = created.json()["access_token"]["id"]

        async with McpClient(f"{base}/mcp", token, elicitation=True) as mcp:
            discovered = await mcp.discover()
            listed = await mcp.list_tools()
            balances = complete(await mcp.call_tool("get_leave_balances", {}))
            done = complete(await mcp.call_tool("request_leave", CASUAL, answer=approve()))
            wrong_host = await mcp.raw("ping", headers={"Host": "verve.example.com"})
            bad_origin = await mcp.raw("ping", headers={"Origin": "https://evil.example.com"})

        anonymous = await http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        revoked = await http.delete(f"/api/v1/me/tokens/{token_id}", headers=signed_in)
        async with McpClient(f"{base}/mcp", token, elicitation=True) as mcp:
            after = await mcp.raw("ping")

    assert discovered.supported_versions[0] == "2026-07-28"
    assert len(listed.tools) == 25
    assert not balances.is_error
    assert done.structured_content["status"] == "executed"
    assert wrong_host.status_code == 421
    assert bad_origin.status_code == 403
    assert anonymous.status_code == 401
    assert anonymous.headers["www-authenticate"] == (
        f'Bearer resource_metadata="http://127.0.0.1:{port}'
        '/.well-known/oauth-protected-resource/mcp"'
    )
    assert revoked.status_code == 204
    assert after.status_code == 401
