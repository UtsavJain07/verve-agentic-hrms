"""`verve-eval cassettes tidy`: a suite's spools merged into its sorted files."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from testkit.cli import plain
from verve.ai.llm.cassettes import FileCassetteStore
from verve.ai.llm.types import EmbedKind
from verve.core.config import RecordSource
from verve_eval.cassettes_cli import DEFAULT_ROOT
from verve_eval.cli import app

TEXTS = ["Casual leave is 12 days a year.", "Sick leave is 12 days a year."]


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def spooled(root: Path) -> Path:
    store = FileCassetteStore(root, "rag-dev", source=RecordSource.FAKE)
    store.put_vectors(
        "fake/hash-384-v1",
        EmbedKind.DOCUMENT,
        TEXTS,
        [[0.5] * 384, [0.25] * 384],
        source=RecordSource.FAKE,
    )
    store.put_scores("fake/lexical-v1", "casual leave", TEXTS, [0.9, 0.4], source=RecordSource.FAKE)
    return root / "rag-dev"


def test_the_default_root_is_the_repository_folder() -> None:
    assert DEFAULT_ROOT.name == "cassettes"
    assert DEFAULT_ROOT.parent.name == "evals"


def test_tidy_merges_the_spools(runner: CliRunner, tmp_path: Path) -> None:
    folder = spooled(tmp_path)
    assert (folder / "spool").is_dir()

    result = runner.invoke(
        app, ["cassettes", "tidy", "--suite", "rag-dev", "--root", str(tmp_path)]
    )

    assert result.exit_code == 0, result.output
    assert plain(result.stdout) == "Tidied rag-dev: 2 vectors, 2 scores, 2 spool files merged.\n"
    assert not (folder / "spool").exists()
    assert len((folder / "embed.jsonl").read_text(encoding="utf-8").splitlines()) == 2
    assert len((folder / "rerank.jsonl").read_text(encoding="utf-8").splitlines()) == 2


def test_tidying_again_changes_nothing(runner: CliRunner, tmp_path: Path) -> None:
    folder = spooled(tmp_path)
    arguments = ["cassettes", "tidy", "--suite", "rag-dev", "--root", str(tmp_path)]
    runner.invoke(app, arguments)
    before = {path.name: path.read_bytes() for path in folder.iterdir()}

    result = runner.invoke(app, arguments)

    assert result.exit_code == 0, result.output
    assert plain(result.stdout) == "Tidied rag-dev: 2 vectors, 2 scores, 0 spool files merged.\n"
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before


def test_tidy_refuses_an_invalid_suite_name(runner: CliRunner, tmp_path: Path) -> None:
    result = runner.invoke(
        app, ["cassettes", "tidy", "--suite", "../elsewhere", "--root", str(tmp_path)]
    )

    assert result.exit_code == 2
    assert plain(result.stderr).startswith("Cannot tidy ../elsewhere: ")


def test_tidy_refuses_a_line_out_of_format(runner: CliRunner, tmp_path: Path) -> None:
    folder = spooled(tmp_path)
    spool = min((folder / "spool").iterdir())
    spool.write_text("not a recording\n", encoding="utf-8")

    result = runner.invoke(
        app, ["cassettes", "tidy", "--suite", "rag-dev", "--root", str(tmp_path)]
    )

    assert result.exit_code == 2
    assert plain(result.stderr).startswith("Cannot tidy rag-dev: ")
    assert spool.exists()
