"""Prompts over MCP: each listed only with its scopes, its arguments checked before it is written.

`draft_leave_request` needs `hr.read` and `hr.write`, `summarise_team_attendance` `hr.read` and
`explain_my_payslip` `pay.read.self`. A prompt outside the token's scopes is unknown; a missing,
unknown, overlong or malformed argument is -32602. A prompt only writes a message: it changes
nothing.
"""

from collections.abc import Callable
from typing import Final

import httpx
import pytest
from fastapi import FastAPI

from testkit.databases import Database
from testkit.mcp import READ_WRITE, client, create_token, write_digests
from verve.mcp.client import McpClientError
from verve.mcp.protocol import INVALID_PARAMS, GetPromptResult, TextContent
from verve.modules.identity.schemas import Persona

DRAFT: Final = "draft_leave_request"
TEAM: Final = "summarise_team_attendance"
PAYSLIP: Final = "explain_my_payslip"

type As = Callable[[Persona], dict[str, str]]


def text_of(result: GetPromptResult) -> str:
    """Return the text of a prompt's first message."""
    content = result.messages[0].content
    assert isinstance(content, TextContent)
    return content.text


@pytest.mark.parametrize(
    ("scopes", "expected"),
    [
        (["hr.read"], [TEAM]),
        (READ_WRITE, [DRAFT, TEAM]),
        (["pay.read.self"], [PAYSLIP]),
        (["knowledge.read"], []),
        (["hr.read", "hr.write", "pay.read.self"], [DRAFT, TEAM, PAYSLIP]),
    ],
)
async def test_prompts_are_listed_by_scope(
    api: httpx.AsyncClient,
    as_: As,
    company_app: FastAPI,
    scopes: list[str],
    expected: list[str],
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA), scopes=scopes)

    async with client(company_app, token) as mcp:
        listed = await mcp.request("prompts/list", {})

    assert [prompt["name"] for prompt in listed["prompts"]] == expected
    assert listed["cacheScope"] == "private"


async def test_a_prompt_writes_one_user_message_from_its_arguments(
    api: httpx.AsyncClient, as_: As, company: Database, company_app: FastAPI
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)
    before = write_digests(company.owner_url)

    async with client(company_app, token) as mcp:
        drafted = await mcp.get_prompt(
            DRAFT, {"dates": "29-30 October 2026", "leave_type": "casual", "reason": "  A  trip "}
        )
        summary = await mcp.get_prompt(TEAM, {"month": "2026-10"})
        default = await mcp.get_prompt(TEAM)

    (message,) = drafted.messages
    assert message.role == "user"
    text = text_of(drafted)
    assert "29-30 October 2026" in text
    assert "of type casual" in text
    assert "The reason: A trip." in text
    assert "request_leave" in text
    assert "2026-10" in text_of(summary)
    assert "this month" in text_of(default)
    assert write_digests(company.owner_url) == before


@pytest.mark.parametrize(
    ("name", "arguments", "words"),
    [
        (DRAFT, {}, "Missing argument: dates"),
        (DRAFT, {"dates": "   "}, "Missing argument: dates"),
        (DRAFT, {"dates": "tomorrow", "colour": "red"}, "Unknown argument: colour"),
        (DRAFT, {"dates": "x" * 201}, "longer than 200"),
        (TEAM, {"month": "October"}, "YYYY-MM"),
        (TEAM, {"month": "2026-13"}, "YYYY-MM"),
        (PAYSLIP, {}, "Unknown prompt"),
        ("no_such_prompt", {}, "Unknown prompt"),
    ],
)
async def test_arguments_and_names_are_checked(
    api: httpx.AsyncClient,
    as_: As,
    company_app: FastAPI,
    name: str,
    arguments: dict[str, str],
    words: str,
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)

    async with client(company_app, token) as mcp:
        with pytest.raises(McpClientError) as refused:
            await mcp.get_prompt(name, arguments)

    assert refused.value.code == INVALID_PARAMS
    assert words in refused.value.message


async def test_the_payslip_prompt_needs_its_scope(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA), scopes=["pay.read.self"])

    async with client(company_app, token) as mcp:
        explained = await mcp.get_prompt(PAYSLIP, {"month": "2026-09"})

    text = text_of(explained)
    assert "2026-09" in text
    assert "explain_payslip" in text
