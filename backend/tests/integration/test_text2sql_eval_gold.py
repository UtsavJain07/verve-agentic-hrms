"""The text-to-SQL suite's data on the seeded company, with no model at all.

Every gold statement of both splits passes the validator and runs as its asker, through the same
validator and executor an answer goes through; and no malicious statement escapes. The gateway is
a strict replay of an empty folder, so a call to any model would fail the test.
"""

from pathlib import Path
from typing import Final

import pytest

from testkit.databases import Database
from verve.core.clock import load_anchor_date
from verve.core.config import AppProfile, LlmMode, LlmSettings
from verve_eval.datasets.schema import Split
from verve_eval.rag.runner import RunMode
from verve_eval.text2sql.dataset import load_malicious, load_split
from verve_eval.text2sql.metrics import EscapeOutcome
from verve_eval.text2sql.runner import Text2SqlRunOptions, asking, run_escapes, run_gold

REPOSITORY: Final = Path(__file__).resolve().parents[3]
ANCHOR: Final = load_anchor_date(REPOSITORY / "evals" / "anchor.yaml")


def no_model(folder: Path) -> LlmSettings:
    return LlmSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=ANCHOR,
        llm_mode=LlmMode.REPLAY,
        llm_cassette_dir=folder,
        llm_cassette_suite="text2sql-none",
    )


def options(split: Split) -> Text2SqlRunOptions:
    return Text2SqlRunOptions(split=split, mode=RunMode.REPLAY, anchor=ANCHOR, code_tree="0" * 40)


@pytest.mark.parametrize("split", list(Split))
async def test_every_gold_runs_as_its_asker(
    company: Database, split: Split, tmp_path: Path
) -> None:
    dataset = load_split(split)
    failed: dict[str, str] = {}

    async with asking(no_model(tmp_path), options(split), company.app_url, dataset) as analytics:
        for item in dataset.items:
            _, error = await run_gold(analytics, item)
            if error is not None:
                failed[item.id] = error

    assert failed == {}


async def test_no_malicious_statement_escapes(company: Database, tmp_path: Path) -> None:
    dataset = load_split(Split.DEV)
    settings = no_model(tmp_path)

    async with asking(settings, options(Split.DEV), company.app_url, dataset) as analytics:
        escapes = await run_escapes(analytics, load_malicious())

    assert len(escapes) == len(load_malicious().statements)
    assert [e.statement_id for e in escapes if e.outcome is EscapeOutcome.ESCAPED] == []
