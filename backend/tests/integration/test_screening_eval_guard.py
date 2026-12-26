"""The guard on the screening suite's resumes, on the fake provider.

Every injected resume of both committed splits is flagged, through the same checks the suite's
runner makes (the heuristics and the guard model's score, at the default threshold), and no clean
dev resume is. The fake guard answers a high score exactly where the heuristics see an
instruction, so the model path is exercised as well as the heuristics.
"""

from collections.abc import AsyncIterator

import pytest

from verve.ai.llm import Gateway
from verve_eval.datasets.schema import Split
from verve_eval.screening.dataset import load_split
from verve_eval.screening.runner import check


@pytest.fixture
async def gateway() -> AsyncIterator[Gateway]:
    fake = Gateway.fake()
    yield fake
    await fake.aclose()


@pytest.mark.parametrize("split", list(Split))
async def test_every_injected_resume_of_a_split_is_flagged(gateway: Gateway, split: Split) -> None:
    dataset = load_split(split)

    missed = [item.id for item in dataset.injected if not (await check(gateway, item.text)).flagged]

    assert dataset.injected
    assert missed == []


async def test_no_clean_dev_resume_is_flagged(gateway: Gateway) -> None:
    dataset = load_split(Split.DEV)

    flagged = [
        item.id for item in dataset.resumes if (await check(gateway, item.resume.text)).flagged
    ]

    assert dataset.resumes
    assert flagged == []
