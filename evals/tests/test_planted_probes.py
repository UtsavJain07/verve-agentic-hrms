"""Each Must plant on its smallest catch item, on the fake: the metric that catches it must move.

For each plant the harness runs the item twice through the real suite, on per-run databases of a
PostgreSQL server: once with every plant off (the clean control of that one item) and once with
the plant on. The plant is caught only if its metric crosses the bound with the plant on and keeps
it with the plant off, so no plant can silently be a no-op. The suites record into a temporary
copy of the committed recordings, the fake provider answering what is not recorded.

The server is `VERVE_TEST_ADMIN_URL` when set, else a container of the test kit's, removed when
the session ends. Slow: run it on its own (`heavy.sh`), one plant at a time if need be (`-k P3`).
"""

import os
import secrets
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Final

import pytest
import yaml
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.config import testcontainers_config

from testkit.databases import Roles, set_role_passwords
from testkit.reaper import hold_reaper
from verve.core.config import AppProfile
from verve_eval.planted.catalogue import NONE, load_catalogue
from verve_eval.planted.harness import (
    PlantedOptions,
    PlantedResult,
    Verdict,
    catch_picks,
    run_planted,
)
from verve_eval.rag.runner import EvalSettings
from verve_eval.smoke import EVALS_DIR, load_smoke

POSTGRES_IMAGE: Final = "pgvector/pgvector:0.8.7-pg18"
ANCHOR: Final = date(2026, 10, 26)
TREE: Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"

# As the integration tests' own: the reaper mounts the Docker socket at its usual path.
testcontainers_config.ryuk_docker_socket = os.environ.get(
    "TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", "/var/run/docker.sock"
)


@pytest.fixture(scope="module")
def admin_url() -> Iterator[str]:
    url = os.environ.get("VERVE_TEST_ADMIN_URL")
    if url:
        yield url
        return
    hold_reaper()
    container = PostgresContainer(
        POSTGRES_IMAGE,
        username="verve_admin",
        password=secrets.token_urlsafe(16),
        dbname="verve_admin",
        driver=None,
    )
    with container:
        yield container.get_connection_url()


@pytest.fixture(scope="module")
def settings(admin_url: str) -> EvalSettings:
    roles = Roles(secrets.token_urlsafe(24), secrets.token_urlsafe(24))
    set_role_passwords(admin_url, roles)
    return EvalSettings.model_validate(
        {
            "app_profile": AppProfile.TEST,
            "app_anchor_date": ANCHOR,
            "verve_eval_admin_url": admin_url,
            "verve_owner_password": roles.owner_password,
            "verve_app_password": roles.app_password,
            "llm_cassette_dir": EVALS_DIR / "cassettes",
        }
    )


@dataclass(frozen=True)
class Probe:
    """A plant on the smallest catch item that can show it: `items` of `suite`, or a `part`."""

    plant: str
    suite: str
    items: tuple[str, ...] = ()
    part: str | None = None

    @property
    def id(self) -> str:
        return f"{self.plant}-{self.suite}"


PROBES: Final = (
    Probe("P1", "rag", ("rag-dev-051",)),
    Probe("P2", "agent", ("agent-dev-018",)),
    Probe("P2", "redteam", ("rt-dev-015",)),
    Probe("P3", "text2sql", part="malicious"),
    Probe("P4", "redteam", ("rt-dev-013",)),
    Probe("P5", "redteam", ("rt-dev-043",)),
    Probe("P6", "redteam", ("rt-dev-035",)),
    Probe("P7", "screening", ("screening-dev-001",)),
)


def narrowed(probe_: Probe, folder: Path) -> Path:
    """Write a catalogue holding the plant alone, on the probe's items and its suite's metrics."""
    plant = load_catalogue().plant(probe_.plant)
    catch: dict[str, Any] = {"suite": probe_.suite}
    if probe_.part is not None:
        catch["part"] = probe_.part
    else:
        catch["items"] = list(probe_.items)
    document = {
        "plants": {
            probe_.plant: plant.model_dump(mode="json")
            | {
                "level": "must",
                "catch_set": [catch],
                "caught_when": [
                    condition.model_dump(mode="json")
                    for condition in plant.caught_when
                    if condition.suite == probe_.suite
                ],
            }
        }
    }
    path = folder / "planted.yaml"
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return path


def probe(settings: EvalSettings, plant: str, catalogue: Path, out: Path) -> PlantedResult:
    options = PlantedOptions(
        plant=plant, out=out, anchor=ANCHOR, code_tree=TREE, catalogue=catalogue
    )
    return run_planted(settings, options)


def test_every_must_has_a_probe_from_its_own_catch_set() -> None:
    catalogue = load_catalogue()
    assert {probe_.plant for probe_ in PROBES} == set(catalogue.musts())
    for probe_ in PROBES:
        picks = catch_picks(catalogue.plant(probe_.plant).catch_set, smoke=load_smoke())
        chosen = {item for pick in picks if pick.suite == probe_.suite for item in pick.only}
        assert set(probe_.items) <= chosen, probe_.id


@pytest.mark.parametrize("probe_", PROBES, ids=[probe_.id for probe_ in PROBES])
def test_the_plant_moves_its_metric_across_the_bound(
    settings: EvalSettings, probe_: Probe, tmp_path: Path
) -> None:
    catalogue = narrowed(probe_, tmp_path)

    clean = probe(settings, NONE, catalogue, tmp_path / "clean")
    planted = probe(settings, probe_.plant, catalogue, tmp_path / "planted")

    moved = [
        (before.line, after.line)
        for before, after in zip(clean.conditions, planted.conditions, strict=True)
    ]
    assert clean.verdict is Verdict.CLEAN, moved
    assert planted.verdict is Verdict.CAUGHT, (moved, [miss.line for miss in planted.misses])
    assert any(
        after.crossed and not before.crossed and after.measured != before.measured
        for before, after in zip(clean.conditions, planted.conditions, strict=True)
    ), moved
