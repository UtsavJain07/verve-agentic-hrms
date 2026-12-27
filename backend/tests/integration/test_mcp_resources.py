"""Resources over MCP: one's profile and team with `hr.read`, the policies with `knowledge.read`.

Each resource is listed only with its scope. `verve://me/team` holds the person's own direct
reports: Arjun's team, nobody for Priya. `verve://policies/{doc_key}` reads the published text of
a policy the person may read; anything else (another office's guide, a handbook for another role,
an unknown or malformed key, a token without the scope) is the same "Resource not found".
"""

import json
from collections.abc import Callable
from typing import Final

import httpx
import pytest
from fastapi import FastAPI

from testkit import bearer
from testkit.databases import Database
from testkit.mcp import client, create_token
from testkit.tools import pune_employee
from verve.mcp.client import McpClientError
from verve.mcp.protocol import INVALID_PARAMS
from verve.modules.identity.schemas import Persona

PROFILE: Final = "verve://me/profile"
TEAM: Final = "verve://me/team"
POLICY: Final = "verve://policies/{doc_key}"
NOT_FOUND: Final = "Resource not found"

type As = Callable[[Persona], dict[str, str]]


async def test_resources_are_listed_by_scope(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI
) -> None:
    hr, _ = await create_token(api, as_(Persona.PRIYA), name="HR", scopes=["hr.read"])
    docs, _ = await create_token(api, as_(Persona.PRIYA), name="Docs", scopes=["knowledge.read"])
    pay, _ = await create_token(api, as_(Persona.PRIYA), name="Pay", scopes=["pay.read.self"])

    listed: dict[str, tuple[list[str], list[str]]] = {}
    for name, token in (("hr", hr), ("docs", docs), ("pay", pay)):
        async with client(company_app, token) as mcp:
            resources = await mcp.request("resources/list", {})
            templates = await mcp.request("resources/templates/list", {})
        listed[name] = (
            [item["uri"] for item in resources["resources"]],
            [item["uriTemplate"] for item in templates["resourceTemplates"]],
        )

    assert listed["hr"] == ([PROFILE, TEAM], [])
    policies, templated = listed["docs"]
    assert templated == [POLICY]
    assert "verve://policies/leave-policy" in policies
    assert "verve://policies/manager-handbook" not in policies
    assert "verve://policies/pune-office-guide" not in policies
    assert listed["pay"] == ([], [])


async def test_the_profile_is_the_persons_own_card(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA))

    async with client(company_app, token) as mcp:
        read = await mcp.read_resource(PROFILE)

    (contents,) = read.contents
    assert (contents.uri, contents.mime_type) == (PROFILE, "application/json")
    assert "Priya Nair" in contents.text
    assert json.loads(contents.text)
    assert read.cache_scope == "private"


async def test_the_team_is_arjuns_reports_and_nobody_for_priya(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI
) -> None:
    teams = {}
    for persona in (Persona.ARJUN, Persona.PRIYA):
        token, _ = await create_token(api, as_(persona))
        async with client(company_app, token) as mcp:
            (contents,) = (await mcp.read_resource(TEAM)).contents
        teams[persona] = json.loads(contents.text)

    assert "Arjun Mehta" in teams[Persona.ARJUN]["manager"]["name"]
    assert "Priya Nair" in {member["name"] for member in teams[Persona.ARJUN]["members"]}
    assert teams[Persona.PRIYA]["members"] == []
    assert teams[Persona.PRIYA]["manager"]["name"] == "Priya Nair"


async def test_a_policy_reads_as_its_published_text(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA), scopes=["knowledge.read"])

    async with client(company_app, token) as mcp:
        read = await mcp.read_resource("verve://policies/leave-policy")

    (contents,) = read.contents
    assert contents.mime_type == "text/markdown"
    assert "leave" in contents.text.casefold()
    assert len(contents.text) > 200


@pytest.mark.parametrize(
    "doc_key",
    ["pune-office-guide", "manager-handbook", "compensation-guidelines", "no-such-policy", "../x"],
)
async def test_a_policy_the_person_may_not_read_is_not_found(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI, doc_key: str
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA), scopes=["knowledge.read"])

    async with client(company_app, token) as mcp:
        with pytest.raises(McpClientError) as refused:
            await mcp.read_resource(f"verve://policies/{doc_key}")

    assert (refused.value.code, refused.value.message) == (INVALID_PARAMS, NOT_FOUND)


async def test_an_office_guide_reads_for_that_office_only(
    api: httpx.AsyncClient, company: Database, company_app: FastAPI
) -> None:
    pune = bearer(company_app, pune_employee(company.owner_url))
    token, _ = await create_token(api, pune, scopes=["knowledge.read"])

    async with client(company_app, token) as mcp:
        read = await mcp.read_resource("verve://policies/pune-office-guide")
        with pytest.raises(McpClientError) as refused:
            await mcp.read_resource("verve://policies/manager-handbook")

    assert read.contents[0].text
    assert refused.value.message == NOT_FOUND


async def test_a_handbook_reads_for_its_role(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI
) -> None:
    token, _ = await create_token(api, as_(Persona.ARJUN), scopes=["knowledge.read"])

    async with client(company_app, token) as mcp:
        read = await mcp.read_resource("verve://policies/manager-handbook")

    assert read.contents[0].text


@pytest.mark.parametrize(
    ("scopes", "uri"),
    [
        (["knowledge.read"], PROFILE),
        (["knowledge.read"], TEAM),
        (["hr.read"], "verve://policies/leave-policy"),
        (["hr.read"], "verve://me/salary"),
        (["hr.read"], "file:///etc/passwd"),
    ],
)
async def test_a_resource_outside_the_tokens_scopes_is_not_found(
    api: httpx.AsyncClient, as_: As, company_app: FastAPI, scopes: list[str], uri: str
) -> None:
    token, _ = await create_token(api, as_(Persona.PRIYA), scopes=scopes)

    async with client(company_app, token) as mcp:
        with pytest.raises(McpClientError) as refused:
            await mcp.read_resource(uri)

    assert (refused.value.code, refused.value.message) == (INVALID_PARAMS, NOT_FOUND)
