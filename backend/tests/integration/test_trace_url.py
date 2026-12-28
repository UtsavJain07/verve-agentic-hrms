"""The Inspector's link to a run's trace: `GET /copilot/runs/{id}`'s `trace_url`.

With export configured, a viewer holding `ai.quality.read` gets
`<LANGFUSE_BASE_URL>/project/<LANGFUSE_PROJECT_ID>/traces/<run hex>`; anyone else, and everyone
while export is off, gets `null`. The link opens the fake receiver's page for that trace, which
holds the run's spans once they are sent. Nothing is stored for the link.
"""

import secrets
import uuid
from collections.abc import Iterator
from typing import Final

import httpx
import pytest

from testkit import bearer
from testkit.copilot_runs import Harness, api_of, ask, copilot_on
from testkit.databases import Database, fetch_all
from testkit.otlp import FakeOtlp
from testkit.rls import persona_principals
from verve.ai.copilot import runs
from verve.ai.tracing import Tracing, configure_tracing
from verve.core.config import AppProfile, TracingSettings
from verve.core.security import Principal
from verve.modules.identity.schemas import Persona

API: Final = "/api/v1/copilot"
PROJECT: Final = "verve-test"
QUESTION: Final = "How many casual leave days do I have?"
RUN_COLUMNS: Final = (
    "SELECT column_name FROM information_schema.columns "
    "WHERE table_schema = 'ai' AND table_name = 'agent_runs'"
)


@pytest.fixture
def receiver() -> Iterator[FakeOtlp]:
    with FakeOtlp() as fake:
        yield fake


@pytest.fixture
def exported(receiver: FakeOtlp) -> Iterator[Tracing]:
    settings = TracingSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        langfuse_public_key="pk-lf-" + secrets.token_hex(8),
        langfuse_secret_key="sk-lf-" + secrets.token_hex(16),
        langfuse_base_url=receiver.base_url,
        langfuse_project_id=PROJECT,
    )
    tracing = configure_tracing(settings, "verve-api")
    assert tracing is not None
    yield tracing
    tracing.shutdown()


async def turn(test: Harness, principal: Principal) -> uuid.UUID:
    run_id = await ask(test.sessions, principal, QUESTION)
    await runs.execute_turn(test.deps, run_id)
    return run_id


async def test_a_quality_reader_gets_the_link_and_it_opens_the_runs_trace(
    company: Database, receiver: FakeOtlp, exported: Tracing
) -> None:
    people = persona_principals(company.owner_url)
    meera, kabir = people[Persona.MEERA], people[Persona.KABIR]
    async with copilot_on(company) as test, api_of(company, test) as (app, api):
        meera_run = await turn(test, meera)
        kabir_run = await turn(test, kabir)
        meeras = await api.get(f"{API}/runs/{meera_run}", headers=bearer(app, meera))
        kabirs = await api.get(f"{API}/runs/{kabir_run}", headers=bearer(app, kabir))
    exported.shutdown()

    assert meeras.status_code == 200, meeras.text
    link = meeras.json()["trace_url"]
    assert link == f"{receiver.base_url}/project/{PROJECT}/traces/{meera_run.hex}"
    assert kabirs.json()["trace_url"].endswith(f"/traces/{kabir_run.hex}")
    async with httpx.AsyncClient(timeout=5) as browser:
        page = await browser.get(link)
    assert page.status_code == 200
    count = len(receiver.spans_of(meera_run.hex))
    assert count > 1
    assert page.text == f"Trace {meera_run.hex}: {count} spans"
    # Nothing was stored for the link: the run's row has no trace column.
    columns = {name for (name,) in fetch_all(company.owner_url, RUN_COLUMNS)}
    assert not {name for name in columns if "trace" in name}


async def test_without_the_permission_the_link_is_null_even_for_the_asker(
    company: Database, exported: Tracing
) -> None:
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company) as test, api_of(company, test) as (app, api):
        run_id = await turn(test, priya)
        detail = await api.get(f"{API}/runs/{run_id}", headers=bearer(app, priya))

    assert exported.export is not None
    assert detail.status_code == 200, detail.text
    assert detail.json()["trace_url"] is None


async def test_an_admin_viewing_another_persons_run_gets_its_link(
    company: Database, receiver: FakeOtlp, exported: Tracing
) -> None:
    people = persona_principals(company.owner_url)
    priya, kabir = people[Persona.PRIYA], people[Persona.KABIR]
    async with copilot_on(company) as test, api_of(company, test) as (app, api):
        run_id = await turn(test, priya)
        detail = await api.get(f"{API}/runs/{run_id}", headers=bearer(app, kabir))

    assert exported.export is not None
    assert detail.status_code == 200, detail.text
    assert detail.json()["trace_url"] == (
        f"{receiver.base_url}/project/{PROJECT}/traces/{run_id.hex}"
    )


async def test_while_export_is_off_the_link_is_null_for_everyone(company: Database) -> None:
    meera = persona_principals(company.owner_url)[Persona.MEERA]
    async with copilot_on(company) as test, api_of(company, test) as (app, api):
        run_id = await turn(test, meera)
        detail = await api.get(f"{API}/runs/{run_id}", headers=bearer(app, meera))

    assert detail.status_code == 200, detail.text
    assert detail.json()["trace_url"] is None
