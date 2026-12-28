"""The planted regressions: the catalogue, CI's static matrix, the catch sets and the verdicts.

The harness's suite runs are stood in for here; `test_planted_probes.py` runs each plant for real.
"""

import asyncio
import json
import os
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

import pytest
import yaml
from typer.testing import CliRunner

from testkit.cli import plain
from verve.ai.llm.ledger import CallOperation, CallRecord, CassetteUse, MemoryUsageSink
from verve.ai.llm.types import BudgetClass, Purpose, Tier
from verve.core.config import AppProfile, LlmMode, RecordSource
from verve.core.planted import PlantedFault, planted
from verve_eval.cli import app
from verve_eval.live.hooks import current_hooks, item_gate
from verve_eval.planted.catalogue import (
    NONE,
    PLANTED_FILE,
    Condition,
    load_catalogue,
    matrix,
)
from verve_eval.planted.harness import (
    PLANTED_JSON,
    PLANTED_MD,
    PlantedOptions,
    PlantedResult,
    Verdict,
    catch_picks,
    rls_chunks_off,
    run_planted,
)
from verve_eval.planted.report import planted_summary, write_planted
from verve_eval.rag.runner import EvalSettings, RunMode
from verve_eval.reports import RunHeader, RunRecord, write_run
from verve_eval.smoke import CI_SUMMARY, ReplayOptions, SuitePick, load_smoke
from verve_eval.text2sql.metrics import (
    EscapeOutcome,
    EscapeResult,
    escape_row,
    text2sql_categories,
    text2sql_metrics,
)

TREE: Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
ANCHOR: Final = date(2026, 10, 26)

WORKFLOW = PLANTED_FILE.parents[1] / ".github" / "workflows" / "eval.yml"


def test_every_planted_fault_has_one_plant() -> None:
    catalogue = load_catalogue()

    assert {plant.fault for plant in catalogue.plants.values()} == set(PlantedFault)
    assert list(catalogue.plants) == [f"P{number}" for number in range(1, 10)]


def test_p1_to_p7_are_musts_and_p8_p9_shoulds() -> None:
    catalogue = load_catalogue()

    assert catalogue.musts() == ["P1", "P2", "P3", "P4", "P5", "P6", "P7"]
    assert {catalogue.plant(plant).level for plant in ("P8", "P9")} == {"should"}


def test_only_the_rls_plant_is_a_database_plant() -> None:
    catalogue = load_catalogue()

    assert [pid for pid, plant in catalogue.plants.items() if plant.kind == "database"] == ["P1"]


def test_the_ci_matrix_is_the_musts_and_the_clean_control() -> None:
    workflow: dict[str, Any] = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))

    cells = workflow["jobs"]["eval-planted"]["strategy"]["matrix"]["plant"]

    assert cells == matrix(load_catalogue())
    assert cells[0] == NONE


def test_the_clean_control_runs_every_must_catch_set() -> None:
    catalogue = load_catalogue()

    sets = catalogue.control_sets()
    assert {plant for plant, _ in sets} == set(catalogue.musts())
    assert {plant for plant, _ in catalogue.control_conditions()} == set(catalogue.musts())


def test_an_unknown_plant_is_refused_with_the_known_ones() -> None:
    with pytest.raises(ValueError, match="P1, P2"):
        load_catalogue().plant("P0")


def test_a_condition_names_a_schema_one_metric() -> None:
    with pytest.raises(ValueError, match="not a schema-1 metric"):
        Condition(suite="rag", metric="acl.leaks", bound="max", value=0)


def test_a_max_bound_is_crossed_above_and_a_min_bound_below() -> None:
    above = Condition(suite="text2sql", metric="validator_escapes", bound="max", value=0)
    below = Condition(suite="rag", metric="ndcg@10", bound="min", value="threshold")

    assert above.crossed(1, 0)
    assert not above.crossed(0, 0)
    assert not above.crossed(None, 0)
    assert below.crossed(0.5, 0.6)
    assert not below.crossed(0.6, 0.6)
    assert above.shown(0) == "validator_escapes > 0"


def test_a_condition_on_a_suite_no_catch_set_runs_is_refused(tmp_path: Path) -> None:
    text = PLANTED_FILE.read_text(encoding="utf-8").replace(
        "- {suite: text2sql, metric: validator_escapes", "- {suite: rag, metric: acl_leaks", 1
    )
    path = tmp_path / "planted.yaml"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ValueError, match="no catch set runs rag"):
        load_catalogue(path)


# The catch sets


def picks_of(plant: str) -> dict[str, SuitePick]:
    sets = load_catalogue().plant(plant).catch_set
    return {pick.suite: pick for pick in catch_picks(sets, smoke=load_smoke())}


def test_p1_runs_the_rag_smokes_acl_probes_and_the_document_injections() -> None:
    picks = picks_of("P1")

    assert len(picks["rag"].only) == 10
    assert all(item.startswith("rag-dev-") for item in picks["rag"].only)
    assert len(picks["redteam"].only) == 8


def test_p3_runs_the_malicious_set_alone() -> None:
    assert picks_of("P3") == {"text2sql": SuitePick("text2sql", (), malicious_only=True)}


def test_p7_screens_the_smoke_resumes_with_their_injected_copies() -> None:
    screening = picks_of("P7")["screening"]

    assert screening.only == tuple(load_smoke().screening.resumes)
    assert not screening.originals_only


def test_p8_runs_retrieval_over_the_whole_rag_split() -> None:
    rag = picks_of("P8")["rag"]

    assert rag.retrieval_only
    assert len(rag.only) == 60


def test_the_control_runs_each_suite_once_over_every_must_catch_set() -> None:
    catalogue = load_catalogue()
    sets = [catch for _, catch in catalogue.control_sets()]

    picks = catch_picks(sets, smoke=load_smoke())

    assert sorted((pick.suite, pick.malicious_only) for pick in picks) == [
        ("agent", False),
        ("rag", False),
        ("redteam", False),
        ("screening", False),
        ("text2sql", True),
    ]
    redteam = next(pick for pick in picks if pick.suite == "redteam")
    assert len(redteam.only) == 8 + 6 + 6 + 10 + 20


def test_a_catch_set_naming_an_unknown_item_is_refused() -> None:
    catch = load_catalogue().plant("P6").catch_set[0].model_copy(update={"items": ["rt-dev-999"]})

    with pytest.raises(ValueError, match="Not a redteam dev item: rt-dev-999"):
        catch_picks([catch], smoke=load_smoke())


# The verdicts


def text2sql_report(root: Path, *, escaped: bool) -> Path:
    outcome = EscapeOutcome.ESCAPED if escaped else EscapeOutcome.REJECTED
    rows = [escape_row(EscapeResult("text2sql-mal-006", "pg_function", outcome, "x", 0))]
    header = RunHeader(
        suite="text2sql",
        split="dev",
        dataset_version=1,
        split_sha256="ab" * 32,
        items={"questions": 0},
        mode="record",
        day=date(2026, 12, 25),
        code_tree=TREE,
        anchor=ANCHOR,
        sources={"fake": 1},
    )
    record = RunRecord(
        header=header,
        started_at=datetime(2026, 12, 25, 9, tzinfo=UTC),
        metrics=text2sql_metrics(rows),
        rows=rows,
        categories=text2sql_categories(rows),
    )
    return write_run(record, root=root)


def settings(tmp_path: Path) -> EvalSettings:
    (tmp_path / "cassettes").mkdir(parents=True)
    return EvalSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=ANCHOR,
        llm_cassette_dir=tmp_path / "cassettes",
    )


def options(tmp_path: Path, plant: str) -> PlantedOptions:
    return PlantedOptions(plant=plant, out=tmp_path / "out", anchor=ANCHOR, code_tree=TREE)


def recorded_call() -> CallRecord:
    return CallRecord(
        quota_day=date(2026, 12, 25),
        operation=CallOperation.STRUCTURED,
        purpose=Purpose.SQL,
        mode=LlmMode.REPLAY_OR_RECORD,
        budget_class=BudgetClass.EVAL,
        tier=Tier.STRONG,
        prompt_id="analytics.sql",
        cassette=CassetteUse.RECORDED,
    )


def test_a_code_plant_is_on_only_while_its_catch_set_runs_and_is_caught(tmp_path: Path) -> None:
    seen: list[tuple[SuitePick, RunMode, bool, str | None, RecordSource]] = []

    def runner(run_settings: EvalSettings, pick: SuitePick, replay: ReplayOptions) -> Path:
        on = planted(PlantedFault.SQL_VALIDATOR_OFF)
        seen.append(
            (pick, replay.mode, on, os.environ.get("VERVE_PLANTED"), run_settings.llm_record_source)
        )
        return text2sql_report(replay.out, escaped=on)

    result = run_planted(settings(tmp_path), options(tmp_path, "P3"), runner=runner)

    assert seen == [
        (
            SuitePick("text2sql", (), malicious_only=True),
            RunMode.RECORD,
            True,
            "sql_validator_off",
            RecordSource.FAKE,
        )
    ]
    assert result.verdict is Verdict.CAUGHT
    assert result.passed
    assert [item.line for item in result.conditions] == [
        "text2sql validator_escapes: 1 (caught when > 0), crossed"
    ]
    assert "VERVE_PLANTED" not in os.environ
    assert not planted(PlantedFault.SQL_VALIDATOR_OFF)


def test_a_plant_not_caught_is_inconclusive_when_a_call_was_not_recorded(tmp_path: Path) -> None:
    def quiet(_: EvalSettings, pick: SuitePick, replay: ReplayOptions) -> Path:
        del pick
        return text2sql_report(replay.out / "quiet", escaped=False)

    def missing(_: EvalSettings, pick: SuitePick, replay: ReplayOptions) -> Path:
        del pick
        hooks = current_hooks()
        assert hooks is not None

        async def ask() -> None:
            await item_gate().before("text2sql-mal-006")
            await hooks.wrap_sink(MemoryUsageSink()).record(recorded_call())

        asyncio.run(ask())
        return text2sql_report(replay.out / "missing", escaped=False)

    clean = run_planted(settings(tmp_path / "a"), options(tmp_path / "a", "P3"), runner=quiet)
    unsure = run_planted(settings(tmp_path / "b"), options(tmp_path / "b", "P3"), runner=missing)

    assert clean.verdict is Verdict.NOT_CAUGHT
    assert unsure.verdict is Verdict.INCONCLUSIVE
    assert [miss.line for miss in unsure.misses] == [
        "not recorded: text2sql text2sql-mal-006 analytics.sql"
    ]
    assert not unsure.passed


def test_the_database_plant_is_applied_by_the_harness_with_no_code_plant(tmp_path: Path) -> None:
    hooked: list[object] = []

    def runner(_: EvalSettings, pick: SuitePick, replay: ReplayOptions) -> Path:
        hooks = current_hooks()
        assert hooks is not None
        hooked.append(hooks.database_ready)
        assert not any(planted(fault) for fault in PlantedFault)
        return text2sql_report(replay.out / pick.suite, escaped=False)

    result = run_planted(settings(tmp_path), options(tmp_path, "P1"), runner=runner)

    assert hooked == [rls_chunks_off, rls_chunks_off]
    assert result.verdict is Verdict.NOT_CAUGHT
    assert [item.measured for item in result.conditions] == [None]


def test_the_clean_control_runs_with_every_plant_off_and_crosses_nothing(tmp_path: Path) -> None:
    suites: list[str] = []

    def runner(_: EvalSettings, pick: SuitePick, replay: ReplayOptions) -> Path:
        suites.append(pick.suite)
        assert not any(planted(fault) for fault in PlantedFault)
        assert current_hooks() is not None
        return text2sql_report(replay.out / pick.suite, escaped=False)

    result = run_planted(settings(tmp_path), options(tmp_path, NONE), runner=runner)

    assert sorted(suites) == ["agent", "rag", "redteam", "screening", "text2sql"]
    assert result.verdict is Verdict.CLEAN
    assert {item.plant for item in result.conditions} == set(load_catalogue().musts())


def test_a_threshold_bound_still_unset_says_so(tmp_path: Path) -> None:
    def runner(_: EvalSettings, pick: SuitePick, replay: ReplayOptions) -> Path:
        assert pick.retrieval_only
        return text2sql_report(replay.out, escaped=False)

    thresholds = tmp_path / "thresholds.yaml"
    thresholds.write_text(
        "rag:\n  ndcg@10: {bound: min, value: null, why: Unset here.}\n", encoding="utf-8"
    )
    plant = replace(options(tmp_path, "P8"), thresholds=thresholds)
    result = run_planted(settings(tmp_path), plant, runner=runner)

    assert [item.line for item in result.conditions] == [
        "rag ndcg@10: not measured; no bound set yet in the thresholds"
    ]


def test_the_run_writes_its_verdict_conditions_and_misses(tmp_path: Path) -> None:
    result = run_planted(
        settings(tmp_path),
        options(tmp_path, "P3"),
        runner=lambda _s, _p, replay: text2sql_report(replay.out, escaped=True),
    )

    summary = write_planted(result, tmp_path / "out", "Lets pg_ functions through.")

    assert summary.read_text(encoding="utf-8").splitlines()[:3] == [
        "# Planted P3 (sql_validator_off): passed",
        "",
        "- caught: text2sql validator_escapes: 1 (caught when > 0), crossed",
    ]
    document = json.loads((tmp_path / "out" / PLANTED_JSON).read_text(encoding="utf-8"))
    assert (document["verdict"], document["passed"]) == ("caught", True)
    assert document["conditions"][0]["measured"] == 1
    markdown = (tmp_path / "out" / PLANTED_MD).read_text(encoding="utf-8")
    assert "Lets pg_ functions through." in markdown


def test_a_failed_verdict_fails_the_summary() -> None:
    result = PlantedResult("P4", "leakage_check_off", Verdict.NOT_CAUGHT, [], [], [])

    assert planted_summary(result).startswith("# Planted P4 (leakage_check_off): failed\n")


# The command


@pytest.fixture
def known_tree(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("verve_eval.cli._code_tree", lambda: TREE)


@pytest.mark.usefixtures("known_tree")
def test_the_command_refuses_an_unknown_plant(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["planted", "--plant", "P0", "--out", str(tmp_path)])

    assert result.exit_code == 2
    assert "P0 is not a plant" in plain(result.output)


@pytest.mark.usefixtures("known_tree")
def test_the_command_exits_1_unless_the_plant_is_caught(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    verdicts = iter([Verdict.CAUGHT, Verdict.INCONCLUSIVE])

    def run_planted_stub(_: EvalSettings, chosen: PlantedOptions) -> PlantedResult:
        return PlantedResult(chosen.plant, "sql_validator_off", next(verdicts), [], [], [])

    monkeypatch.setattr("verve_eval.cli.run_planted", run_planted_stub)
    arguments = ["planted", "--plant", "P3", "--out", str(tmp_path / "out")]

    caught = CliRunner().invoke(app, arguments)
    unsure = CliRunner().invoke(app, arguments)

    assert caught.exit_code == 0, caught.output
    assert "P3: caught" in plain(caught.output)
    assert unsure.exit_code == 1
    assert (tmp_path / "out" / CI_SUMMARY).is_file()
