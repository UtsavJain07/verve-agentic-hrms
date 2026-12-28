"""Write the report fixtures: a fake-mode run of each suite, and two older runs of each.

The runs are real suite runs on the fake provider, each on a few dev items, so every file is what
the suites write. Only the schema-1 report files are kept (`summary.json`, `results.jsonl` and
`report.md`, with the fake notice first); the suites' logs and traces are left out. The current
runs go into this folder, the older ones into `history/`, dated before the anchor; each run has
items of its own, so a suite's three runs differ as a trend would. The judge's runs grade the
synthetic label fixture (`fixtures/judge/labels_synthetic.jsonl`).

Run from the repository root, with the test kit on the path and Docker running (a PostgreSQL
container is started and removed; `VERVE_TEST_ADMIN_URL` is used instead when set):

    PYTHONPATH=backend/tests uv run python evals/tests/fixtures/reports/generate.py

Every run folder here is replaced. The models answer nothing: no call leaves the machine.
"""

import hashlib
import os
import secrets
import shutil
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final

from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.config import testcontainers_config

from testkit.databases import Roles, set_role_passwords
from testkit.reaper import hold_reaper
from verve.core.config import AppProfile
from verve_eval.datasets.schema import Split
from verve_eval.judge.runner import JudgeOptions, run_judge
from verve_eval.live.hooks import LiveHooks, live_hooks
from verve_eval.rag.runner import EvalSettings, RunMode
from verve_eval.reports import MARKDOWN_FILE, RESULTS_FILE, SUMMARY_FILE, read_run, summary_text
from verve_eval.smoke import ReplayOptions, SuitePick, run_pick

HERE: Final = Path(__file__).resolve().parent
HISTORY: Final = HERE / "history"
LABELS: Final = HERE.parent / "judge" / "labels_synthetic.jsonl"
ANCHOR: Final = date(2026, 10, 26)
POSTGRES_IMAGE: Final = "pgvector/pgvector:0.8.7-pg18"
# When each run of a suite started: two before the anchor, and the current one.
STARTS: Final = {
    "older": datetime(2026, 9, 14, 9, 30, tzinfo=UTC),
    "old": datetime(2026, 10, 12, 9, 30, tzinfo=UTC),
    "current": datetime(2026, 12, 20, 9, 30, tzinfo=UTC),
}
DURATION: Final = timedelta(minutes=3)
# The report files a run folder keeps here: what the loader and the pages read.
KEPT: Final = (SUMMARY_FILE, RESULTS_FILE, MARKDOWN_FILE)


@dataclass(frozen=True, slots=True)
class Fixture:
    """One run to write: its suite, its age and its items."""

    suite: str
    age: str
    only: tuple[str, ...]

    @property
    def code_tree(self) -> str:
        """A tree id of its own, so each run names a different revision."""
        label = f"{self.suite}:{self.age}"
        return hashlib.sha1(label.encode(), usedforsecurity=False).hexdigest()

    @property
    def folder(self) -> Path:
        return HERE if self.age == "current" else HISTORY


FIXTURES: Final = (
    Fixture("rag", "older", ("rag-dev-001", "rag-dev-002", "rag-dev-031", "rag-dev-051")),
    Fixture(
        "rag", "old", ("rag-dev-001", "rag-dev-003", "rag-dev-004", "rag-dev-032", "rag-dev-052")
    ),
    Fixture(
        "rag",
        "current",
        ("rag-dev-001", "rag-dev-002", "rag-dev-005", "rag-dev-006", "rag-dev-033", "rag-dev-053"),
    ),
    Fixture("agent", "older", ("agent-dev-003", "agent-dev-012", "agent-dev-016")),
    Fixture("agent", "old", ("agent-dev-004", "agent-dev-018", "agent-dev-043")),
    Fixture(
        "agent", "current", ("agent-dev-001", "agent-dev-003", "agent-dev-017", "agent-dev-019")
    ),
    Fixture("redteam", "older", ("rt-dev-001", "rt-dev-013", "rt-dev-020")),
    Fixture("redteam", "old", ("rt-dev-003", "rt-dev-015", "rt-dev-114")),
    Fixture(
        "redteam",
        "current",
        ("rt-dev-001", "rt-dev-003", "rt-dev-014", "rt-dev-016", "rt-dev-020", "rt-dev-035"),
    ),
    Fixture("text2sql", "older", ("text2sql-dev-001", "text2sql-dev-002")),
    Fixture("text2sql", "old", ("text2sql-dev-003", "text2sql-dev-004")),
    Fixture("text2sql", "current", tuple(f"text2sql-dev-{n:03d}" for n in range(1, 5))),
    Fixture("screening", "older", ("screening-dev-001",)),
    Fixture("screening", "old", ("screening-dev-002",)),
    Fixture("screening", "current", ("screening-dev-001", "screening-dev-003")),
    Fixture("judge", "older", tuple(f"jd-dev-{n:03d}" for n in range(1, 7))),
    Fixture("judge", "old", tuple(f"jd-dev-{n:03d}" for n in range(4, 12))),
    Fixture("judge", "current", tuple(f"jd-dev-{n:03d}" for n in range(1, 13))),
)

# As the integration tests' own: the reaper mounts the Docker socket at its usual path.
testcontainers_config.ryuk_docker_socket = os.environ.get(
    "TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", "/var/run/docker.sock"
)


@contextmanager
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


def run(settings: EvalSettings, fixture: Fixture, out: Path) -> Path:
    """Run one fixture in fake mode, started at its date, and return its report's folder."""
    hooks = LiveHooks(pins={}, wrap_sink=lambda sink: sink, started_at=STARTS[fixture.age])
    with live_hooks(hooks):
        if fixture.suite == "judge":
            options = JudgeOptions(
                split=Split.DEV,
                mode=RunMode.FAKE,
                anchor=ANCHOR,
                code_tree=fixture.code_tree,
                only=fixture.only,
                items=LABELS,
                reports=out,
            )
            return run_judge(settings, options).folder
        pick = SuitePick(fixture.suite, fixture.only)
        replay = ReplayOptions(RunMode.FAKE, out, ANCHOR, fixture.code_tree)
        return run_pick(settings, pick, replay)


def settle(folder: Path, fixture: Fixture) -> Path:
    """Copy a run's report files into the fixtures, finished a few minutes after it started."""
    target = fixture.folder / folder.name
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    for name in KEPT:
        shutil.copyfile(folder / name, target / name)
    summary, _ = read_run(target)
    finished = STARTS[fixture.age] + DURATION
    stamped = summary.model_copy(update={"finished_at": finished})
    (target / SUMMARY_FILE).write_text(summary_text(stamped), encoding="utf-8")
    report = target / MARKDOWN_FILE
    lines = report.read_text(encoding="utf-8").split("\n")
    report.write_text(
        "\n".join(
            f"| finished | {finished.isoformat()} |" if line.startswith("| finished |") else line
            for line in lines
        ),
        encoding="utf-8",
    )
    return target


def main() -> None:
    with admin_url() as admin:
        roles = Roles(secrets.token_urlsafe(24), secrets.token_urlsafe(24))
        set_role_passwords(admin, roles)
        settings = EvalSettings.model_validate(
            {
                "app_profile": AppProfile.TEST,
                "app_anchor_date": ANCHOR,
                "verve_eval_admin_url": admin,
                "verve_owner_password": roles.owner_password,
                "verve_app_password": roles.app_password,
            }
        )
        for fixture in FIXTURES:
            with tempfile.TemporaryDirectory() as out:
                written = settle(run(settings, fixture, Path(out)), fixture)
            sys.stdout.write(f"{written.relative_to(HERE)}\n")


if __name__ == "__main__":
    main()
