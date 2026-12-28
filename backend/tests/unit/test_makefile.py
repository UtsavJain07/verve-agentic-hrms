"""What the Makefile's stack targets promise, read from their recipes.

- `make down` and `make destroy` load only the base compose file, so a service that only an overlay
  defines is invisible to them unless they pass `--remove-orphans`: `make e2e` starts the fake trace
  receiver from `infra/compose.e2e-trace.yml`, and it once kept running after the stack was gone.
- `make e2e` restarts the API to put the trace receiver beside it. CI runs it after `make up-replay`
  and wants strict replay; `make cassettes` runs it after `make up-record` to record the journeys,
  and once lost its recording mode there, so a fresh recording of the suite could record nothing.
"""

import re
from pathlib import Path
from typing import Final

import pytest

REPOSITORY: Final = Path(__file__).resolve().parents[3]
MAKEFILE: Final = REPOSITORY / "Makefile"


def recipe(target: str) -> list[str]:
    """Return the command lines of `target`'s recipe in the Makefile."""
    lines = MAKEFILE.read_text().splitlines()
    rule = re.compile(rf"{re.escape(target)}:(\s|$)")
    start = next(i for i, line in enumerate(lines) if rule.match(line))
    commands = []
    for line in lines[start + 1 :]:
        if not line.startswith("\t"):
            break
        commands.append(line.strip())
    return commands


def variable(name: str) -> str:
    """Return the value the Makefile gives `name` (`?=`, `=` or `:=`)."""
    found = re.search(rf"^{re.escape(name)}\s*[?:]?=\s*(.*)$", MAKEFILE.read_text(), re.MULTILINE)
    assert found, f"the Makefile sets no {name}"
    return found.group(1).strip()


@pytest.mark.parametrize("target", ["down", "destroy"])
def test_stopping_the_stack_removes_containers_that_only_an_overlay_defines(target: str) -> None:
    downs = [command for command in recipe(target) if " down" in command]
    assert downs, f"make {target} runs no docker compose down"
    assert all("--remove-orphans" in command for command in downs)


def test_make_e2e_restarts_the_api_with_the_trace_receiver_in_the_mode_it_is_given() -> None:
    restart = [command for command in recipe("e2e") if "compose.e2e-trace.yml" in command]
    assert restart, "make e2e no longer starts the trace receiver from its overlay"
    assert all("$(E2E_MODE)" in command for command in restart)
    assert not any("LLM_MODE=" in command for command in restart), "the mode is written in again"


def test_make_e2e_replays_strictly_unless_told_otherwise() -> None:
    assert variable("E2E_MODE").split() == ["LLM_MODE=replay", "VERVE_CASSETTE_MOUNT=ro"]


def test_make_cassettes_runs_the_journeys_in_its_recording_mode() -> None:
    commands = recipe("cassettes")
    journeys = [command for command in commands if command.startswith("$(MAKE) e2e")]
    assert len(journeys) == 1
    settings = re.search(r'E2E_MODE="([^"]*)"', journeys[0])
    assert settings, "make cassettes runs make e2e in strict replay, which records nothing"
    assert settings.group(1).split() == [
        "LLM_MODE=replay_or_record",
        "LLM_RECORD_SOURCE=$(SOURCE)",
        "VERVE_CASSETTE_MOUNT=rw",
    ]
    stack = commands.index("$(MAKE) up-record LLM_RECORD_SOURCE=$(SOURCE)")
    assert stack < commands.index(journeys[0]), "the journeys run before the recording stack is up"
