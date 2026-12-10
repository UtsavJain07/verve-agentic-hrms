"""Every persona signs in to the seeded company and opens the main screens."""

import httpx
import pytest

from testkit import sign_in_as
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona


@pytest.mark.parametrize("persona", list(Persona))
async def test_each_persona_signs_in_and_opens_the_main_screens(
    api: httpx.AsyncClient, persona: Persona
) -> None:
    headers = await sign_in_as(api, persona)

    me = await api.get("/api/v1/auth/me", headers=headers)
    people = await api.get("/api/v1/people", headers=headers)
    tree = await api.get("/api/v1/org/tree", headers=headers)
    summary = await api.get("/api/v1/dashboard/summary", headers=headers)

    assert me.status_code == 200, me.text
    assert me.json()["email"] == PERSONA_EMAILS[persona]
    assert people.status_code == 200, people.text
    assert people.json()["items"]
    assert tree.status_code == 200, tree.text
    assert summary.status_code == 200, summary.text
