"""`evals/live.yaml`: the model each tier is pinned to in a live run, and what an item costs.

A live run pins every chat tier it calls to one model (`fast`, `strong`, `judge`), passed to the
gateway as its tier pins: no failover, a call waits for its own model's quota or stops. Workers AI
has one model per operation already. The estimates are each suite's mean requests and tokens per
item on each tier, from its recorded dev runs; the runner checks them against the day's budget
before each item.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Final

import yaml
from pydantic import BaseModel, ConfigDict, Field

from verve.ai.llm.types import Tier
from verve_eval.live.ledger import Estimate

LIVE_FILE: Final = Path(__file__).resolve().parents[3] / "live.yaml"
PINNED_TIERS: Final = frozenset({Tier.FAST, Tier.STRONG, Tier.JUDGE})


class _Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TierEstimate(_Schema):
    """What one item of a suite uses of a tier's model, on average.

    Attributes:
        requests: Requests per item.
        tokens: Tokens (in and out) per item.
    """

    requests: float = Field(ge=0)
    tokens: float = Field(ge=0)


class LiveConfig(_Schema):
    """`evals/live.yaml`.

    Attributes:
        pins: The model each chat tier is pinned to.
        estimates: Per suite, per tier, what one item uses.
        why: Where the estimates come from.
    """

    pins: dict[Tier, str]
    estimates: dict[str, dict[Tier, TierEstimate]]
    why: str

    def pinned(self) -> dict[Tier, str]:
        """Return the pins the gateway takes."""
        return dict(self.pins)

    def item_estimate(self, suite: str) -> dict[str, Estimate]:
        """Return, per pinned model, what one item of a suite is expected to use.

        Raises:
            KeyError: If the file has no estimate for the suite.
        """
        by_model: dict[str, Estimate] = {}
        for tier, estimate in self.estimates[suite].items():
            model = self.pins.get(tier)
            if model is None:
                continue
            known = by_model.get(model, Estimate(requests=0.0, tokens=0.0))
            by_model[model] = Estimate(
                requests=known.requests + estimate.requests, tokens=known.tokens + estimate.tokens
            )
        return by_model


def load_live_config(path: Path = LIVE_FILE) -> LiveConfig:
    """Read `evals/live.yaml`.

    Raises:
        OSError: If the file cannot be read.
        ValueError: If it breaks the schema, or pins a tier a live run does not pin.
    """
    config = LiveConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    unpinnable = sorted(tier.value for tier in config.pins if tier not in PINNED_TIERS)
    if unpinnable:
        raise ValueError(f"{path.name} pins {', '.join(unpinnable)}: only fast, strong and judge.")
    return config


def pins_by_name(pins: Mapping[Tier, str]) -> dict[str, str]:
    """Return pins keyed by the tier's name, as reports record them."""
    return {tier.value: model for tier, model in pins.items()}
