"""The commands that reach the AI gateway: the seed's gateway, the reindex and the memory probe."""

import json
import secrets
from pathlib import Path
from typing import Any, Final

import pytest
from typer.testing import CliRunner

from testkit.cli import plain
from verve import cli
from verve.ai.llm import Gateway
from verve.core.config import LlmMode, MaintenanceSettings
from verve.ops.memory_probe import MemoryReport, ProbeError
from verve.seed.store import SeedOutcome, SeedResult

FAKE_MODELS: Final = {"LLM_MODE": "fake"}


def postgres_url() -> str:
    return f"postgresql://verve_owner:{secrets.token_hex(8)}@db.example.com:5432/verve"


class Calls:
    """Stands in for a coroutine function: remembers its calls and returns a fixed result."""

    def __init__(self, result: Any = None) -> None:
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self._result = result

    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append((args, kwargs))
        return self._result


class WatchedGateway:
    """A gateway on the fake provider, and what the command did with it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.gateway = Gateway.fake()
        self.built: list[tuple[Any, dict[str, Any]]] = []
        self.closed = 0
        monkeypatch.setattr(self.gateway, "aclose", self._close)
        monkeypatch.setattr(cli, "gateway_from_settings", self._build)

    def _build(self, settings: Any, **parts: Any) -> Gateway:
        self.built.append((settings, parts))
        return self.gateway

    async def _close(self) -> None:
        self.closed += 1


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def report(*, answered: int, questions: int = 5, peak: float = 210.0) -> MemoryReport:
    return MemoryReport(
        peak_rss_mib=peak,
        children_peak_rss_mib=60.0,
        cgroup_peak_mib=None,
        questions=questions,
        answers_completed=answered,
        answers_abstained=1,
        chunks=8,
        copilot_outcome="executed",
        analytics_status="answered",
        mcp_status="executed",
    )


def test_the_help_lists_the_knowledge_and_probe_commands(runner: CliRunner) -> None:
    result = runner.invoke(cli.app, [])

    assert "knowledge" in plain(result.output)
    assert "probe" in plain(result.output)


def test_the_seed_embeds_through_a_gateway_from_its_settings_and_closes_it(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    watched = WatchedGateway(monkeypatch)
    seed_database = Calls(SeedResult(SeedOutcome.SEEDED, 150))
    monkeypatch.setattr(cli, "seed_database", seed_database)
    env = {"DATABASE_URL_DIRECT": postgres_url(), **FAKE_MODELS}

    result = runner.invoke(cli.app, ["seed"], env=env)

    assert result.exit_code == 0, result.output
    ((_, kwargs),) = seed_database.calls
    assert kwargs["gateway"] is watched.gateway
    ((settings, parts),) = watched.built
    assert isinstance(settings, MaintenanceSettings)
    assert settings.llm_mode is LlmMode.FAKE
    assert parts == {"sessions": None, "redis": None}
    assert watched.closed == 1


def test_reindex_clears_the_vectors_of_other_models_as_the_schema_owner(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    watched = WatchedGateway(monkeypatch)
    reindex = Calls(3)
    monkeypatch.setattr(cli, "reindex_knowledge", reindex)
    url = postgres_url()

    result = runner.invoke(
        cli.app, ["knowledge", "reindex"], env={"DATABASE_URL_DIRECT": url, **FAKE_MODELS}
    )

    assert result.exit_code == 0, result.output
    ((args, kwargs),) = reindex.calls
    assert args == (url,)
    assert kwargs["model"] == "fake/hash-384-v1"
    assert kwargs["ids"].stream == "cli"
    assert watched.closed == 1
    assert (
        "Cleared 3 passage vectors of other models; the embedding job makes them again with "
        "fake/hash-384-v1." in plain(result.stdout)
    )
    assert url not in plain(result.output)


def test_reindex_needs_the_direct_url(runner: CliRunner) -> None:
    result = runner.invoke(cli.app, ["knowledge", "reindex"])

    assert result.exit_code == 2
    assert "DATABASE_URL_DIRECT: Field required" in plain(result.stderr)


def probe_files(tmp_path: Path) -> tuple[Path, Path]:
    document, questions = tmp_path / "policy.md", tmp_path / "questions.json"
    document.write_text("# Volunteering leave\n\nTwo days a year.\n", encoding="utf-8")
    questions.write_text(json.dumps(["How many days of volunteering leave?"]), encoding="utf-8")
    return document, questions


def test_the_probe_prints_and_writes_its_report_and_passes_within_the_limit(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    probe = Calls(report(answered=5))
    monkeypatch.setattr(cli, "run_probe", probe)
    document, questions = probe_files(tmp_path)
    written = tmp_path / "memory" / "report.json"

    result = runner.invoke(
        cli.app,
        [
            "probe",
            "memory",
            "--document",
            str(document),
            "--questions",
            str(questions),
            "--record",
            "--report",
            str(written),
        ],
    )

    assert result.exit_code == 0, result.output
    ((_, kwargs),) = probe.calls
    assert kwargs == {"document": document, "questions": questions, "record": True}
    printed = json.loads(plain(result.stdout))
    assert printed == json.loads(written.read_text(encoding="utf-8"))
    assert (printed["ok"], printed["peak_rss_mib"], printed["limit_mib"]) == (True, 210.0, 450)


@pytest.mark.parametrize(
    "result",
    [report(answered=4), report(answered=5, peak=400.0), report(answered=0, questions=0)],
    ids=["unanswered", "too-much-memory", "nothing-asked"],
)
def test_the_probe_fails_when_a_question_is_unanswered_or_memory_runs_over(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, result: MemoryReport
) -> None:
    monkeypatch.setattr(cli, "run_probe", Calls(result))
    document, questions = probe_files(tmp_path)

    outcome = runner.invoke(
        cli.app, ["probe", "memory", "--document", str(document), "--questions", str(questions)]
    )

    assert outcome.exit_code == 1
    assert json.loads(plain(outcome.stdout))["ok"] is False


def test_the_probe_fails_without_a_report_when_a_step_fails(
    runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def failing(*args: object, **kwargs: object) -> MemoryReport:  # noqa: ARG001
        raise ProbeError("The probe's publishing failed with HTTP 409.")

    monkeypatch.setattr(cli, "run_probe", failing)
    document, questions = probe_files(tmp_path)

    outcome = runner.invoke(
        cli.app, ["probe", "memory", "--document", str(document), "--questions", str(questions)]
    )

    assert outcome.exit_code == 1
    assert plain(outcome.stdout) == ""
    assert "publishing failed with HTTP 409" in plain(outcome.stderr)


def test_the_probe_refuses_questions_it_cannot_read(runner: CliRunner, tmp_path: Path) -> None:
    document, questions = probe_files(tmp_path)
    questions.write_text('{"question": "not a list"}', encoding="utf-8")

    outcome = runner.invoke(
        cli.app, ["probe", "memory", "--document", str(document), "--questions", str(questions)]
    )

    assert outcome.exit_code == 2
    assert "must hold a JSON list of questions" in plain(outcome.stderr)
