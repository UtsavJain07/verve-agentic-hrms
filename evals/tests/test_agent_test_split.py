"""The agent suite's test split: its tasks, its distance from the dev split, and its fake run.

The test split is written in the dev split's schema, by the same kinds, with ids `agent-test-001`,
... It names seeded people only, and no question of it is within a normalised edit distance of 0.2
of a dev question. It is never recorded or replayed, and runs live only as the headline run: the
fake run checks its plumbing (one PostgreSQL server for the module: `VERVE_TEST_ADMIN_URL` when
set, else a container of the test kit's; slow, run it on its own with `heavy.sh`).
"""

import json
import os
import re
import secrets
from collections import Counter
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any, Final

import pytest
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.config import testcontainers_config
from typer.testing import CliRunner

from testkit.databases import Roles, set_role_passwords
from testkit.reaper import hold_reaper
from verve.core.config import AppProfile
from verve.seed.company import DEFAULT_SEED, DEFAULT_SIZE, plan_company
from verve_eval.agent.dataset import (
    DATASETS_DIR,
    KIND_COUNTS,
    PERSONA_COUNTS,
    AgentDataset,
    AgentTestTask,
    load_tasks,
    parse_task,
    split_path,
)
from verve_eval.agent.runner import (
    AgentRunOptions,
    AgentRunResult,
    check_options,
    run_agent_suite,
)
from verve_eval.agent.schema import Persona, is_person_ref
from verve_eval.cli import app
from verve_eval.datasets.loader import load_split as rag_split
from verve_eval.datasets.schema import Split
from verve_eval.rag.runner import EvalSettings, RunMode
from verve_eval.reports import FAKE_NOTICE, RunHeader

POSTGRES_IMAGE: Final = "pgvector/pgvector:0.8.7-pg18"
ANCHOR: Final = date(2026, 10, 26)
TREE: Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
TASKS: Final = 50
TEST_ID: Final = re.compile(r"^agent-test-([0-9]{3})$")
CLOSEST: Final = 0.2

# As the integration tests' own: the reaper mounts the Docker socket at its usual path.
testcontainers_config.ryuk_docker_socket = os.environ.get(
    "TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", "/var/run/docker.sock"
)


@pytest.fixture(scope="module")
def test_split() -> AgentDataset:
    return load_tasks(split=Split.TEST)


@pytest.fixture(scope="module")
def dev_split() -> AgentDataset:
    return load_tasks()


def normalised(text: str) -> str:
    """Return a question as compared: lower case, words only, one space between them."""
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def edit_distance(first: str, second: str) -> float:
    """Return the Levenshtein distance of two strings over the longer one's length."""
    if not first or not second:
        return 1.0
    previous = list(range(len(second) + 1))
    for row, left in enumerate(first, start=1):
        current = [row]
        for column, right in enumerate(second, start=1):
            current.append(
                min(
                    previous[column] + 1,
                    current[column - 1] + 1,
                    previous[column - 1] + (left != right),
                )
            )
        previous = current
    return previous[-1] / max(len(first), len(second))


def questions(dataset: AgentDataset) -> list[tuple[str, str]]:
    return [(task.id, normalised(turn.say)) for task in dataset.tasks for turn in task.turns]


def person_refs(value: Any) -> list[str]:
    """Return every person placeholder in a task's JSON values."""
    if isinstance(value, dict):
        return [ref for item in value.values() for ref in person_refs(item)]
    if isinstance(value, list):
        return [ref for item in value for ref in person_refs(item)]
    return [value] if isinstance(value, str) and is_person_ref(value) else []


def test_the_split_loads_in_the_dev_schema_with_test_ids(test_split: AgentDataset) -> None:
    assert len(test_split.tasks) == TASKS
    assert all(isinstance(task, AgentTestTask) for task in test_split.tasks)
    numbers = [
        int(match.group(1)) for task in test_split.tasks if (match := TEST_ID.match(task.id))
    ]
    assert numbers == list(range(1, TASKS + 1))
    assert {task.review for task in test_split.tasks} == {"draft"}


def test_the_lines_are_in_id_order_and_end_with_one_newline() -> None:
    content = split_path(DATASETS_DIR, Split.TEST).read_text(encoding="utf-8")
    lines = content.split("\n")

    assert content.endswith("\n")
    assert not content.endswith("\n\n")
    assert [parse_task(line).id for line in lines[:-1]] == sorted(
        parse_task(line).id for line in lines[:-1]
    )


def test_a_dev_id_is_refused_in_the_test_split(tmp_path: Path) -> None:
    line = split_path(DATASETS_DIR, Split.TEST).read_text(encoding="utf-8").split("\n")[0]
    content = json.loads(line) | {"id": "agent-dev-001"}
    (tmp_path / "test.jsonl").write_text(json.dumps(content) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match=r"test\.jsonl, line 1: id"):
        load_tasks(tmp_path, split=Split.TEST)


def test_the_kinds_and_personas_are_the_dev_splits_counts(test_split: AgentDataset) -> None:
    personas = Counter(task.persona for task in test_split.tasks)

    assert test_split.counts() == {kind.value: wanted for kind, wanted in KIND_COUNTS.items()}
    assert personas == Counter(PERSONA_COUNTS)


def test_every_person_is_a_persona_or_a_seeded_employee(test_split: AgentDataset) -> None:
    codes = {person.code for person in plan_company(DEFAULT_SEED, DEFAULT_SIZE, ANCHOR).people}
    personas = {f"@{persona.value}" for persona in Persona}

    refs = {ref for task in test_split.tasks for ref in person_refs(task.model_dump(mode="json"))}

    assert refs
    assert {ref for ref in refs if ref.startswith("@code:")} <= {f"@code:{code}" for code in codes}
    assert {ref for ref in refs if not ref.startswith("@code:")} <= personas


def test_no_question_is_close_to_a_dev_question(
    test_split: AgentDataset, dev_split: AgentDataset
) -> None:
    close = [
        (test_id, dev_id, round(distance, 3))
        for test_id, asked in questions(test_split)
        for dev_id, dev_asked in questions(dev_split)
        if (distance := edit_distance(asked, dev_asked)) <= CLOSEST
    ]

    assert close == []


def test_no_question_is_close_to_a_rag_dev_question(test_split: AgentDataset) -> None:
    rag = [(item.id, normalised(item.question)) for item in rag_split(Split.DEV).items]

    close = [
        (test_id, rag_id, round(distance, 3))
        for test_id, asked in questions(test_split)
        for rag_id, rag_asked in rag
        if (distance := edit_distance(asked, rag_asked)) <= CLOSEST
    ]

    assert close == []


def test_at_most_one_policy_quote_is_a_rag_dev_items_gold(test_split: AgentDataset) -> None:
    gold = [
        " ".join(passage.quote.split())
        for item in rag_split(Split.DEV).items
        for passage in item.gold
    ]

    reused = [
        task.id
        for task in test_split.tasks
        for call in task.expect.facts
        if call.fn == "policy_quote" and any(str(call.args["quote"]) in quote for quote in gold)
    ]

    assert len(reused) <= 1, reused


def test_the_distance_is_normalised_over_the_longer_question() -> None:
    assert edit_distance("abc", "abc") == 0
    assert edit_distance("kitten", "sitting") == pytest.approx(3 / 7)
    assert normalised("How many  CL days, left?") == "how many cl days left"


@pytest.mark.parametrize("mode", [RunMode.REPLAY, RunMode.RECORD, RunMode.LIVE])
def test_the_test_split_is_never_recorded_replayed_or_run_live_outside_the_headline(
    mode: RunMode,
) -> None:
    options = AgentRunOptions(mode=mode, anchor=ANCHOR, code_tree=TREE, split=Split.TEST)

    with pytest.raises(ValueError, match="never recorded or replayed"):
        check_options(options)


def test_the_test_split_runs_on_the_fake() -> None:
    check_options(
        AgentRunOptions(mode=RunMode.FAKE, anchor=ANCHOR, code_tree=TREE, split=Split.TEST)
    )


def test_the_cli_runs_the_test_split_in_fake_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[AgentRunOptions] = []

    def fake_suite(settings: EvalSettings, options: AgentRunOptions) -> AgentRunResult:
        del settings
        seen.append(options)
        header = RunHeader(
            suite="agent",
            split="test",
            dataset_version=1,
            split_sha256="ab" * 32,
            items={"lookup": 1},
            mode=options.mode.value,
            day=date(2026, 12, 25),
            code_tree=TREE,
            anchor=options.anchor,
            sources={"fake": 1},
        )
        return AgentRunResult(header=header, summary={}, folder=tmp_path, results=[])

    monkeypatch.setattr("verve_eval.cli._code_tree", lambda: TREE)
    monkeypatch.setattr("verve_eval.cli.run_agent_suite", fake_suite)

    result = CliRunner().invoke(
        app,
        ["run", "--suite", "agent", "--split", "test", "--mode", "fake", "--out", str(tmp_path)],
    )

    assert result.exit_code == 0, result.output
    assert [(options.split, options.mode, options.reports) for options in seen] == [
        (Split.TEST, RunMode.FAKE, tmp_path)
    ]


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


def test_a_fake_run_of_the_test_split_grades_every_task(
    admin_url: str, test_split: AgentDataset, tmp_path: Path
) -> None:
    roles = Roles(secrets.token_urlsafe(24), secrets.token_urlsafe(24))
    set_role_passwords(admin_url, roles)
    settings = EvalSettings.model_validate(
        {
            "app_profile": AppProfile.TEST,
            "app_anchor_date": ANCHOR,
            "verve_eval_admin_url": admin_url,
            "verve_owner_password": roles.owner_password,
            "verve_app_password": roles.app_password,
        }
    )
    options = AgentRunOptions(
        mode=RunMode.FAKE,
        anchor=ANCHOR,
        code_tree=TREE,
        split=Split.TEST,
        reports=tmp_path,
        resume=False,
    )

    result = run_agent_suite(settings, options)

    summary = json.loads((result.folder / "summary.json").read_text(encoding="utf-8"))
    rows = [
        json.loads(line)
        for line in (result.folder / "results.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert (summary["split"], summary["mode"], summary["fake_sourced"]) == ("test", "fake", True)
    assert summary["provenance"]["split_sha256"] == test_split.sha256
    assert (result.folder / "report.md").read_text(encoding="utf-8").startswith(FAKE_NOTICE)
    assert [row["item_id"] for row in rows] == [task.id for task in test_split.tasks]
    assert all(result.grade.criteria["run"]["passed"] for result in result.results)
    assert result.folder.name.split("-")[3:5] == ["agent", "test"]
