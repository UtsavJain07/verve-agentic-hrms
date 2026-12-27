"""`Gateway.tier_enabled`: the registry decides, never the mode."""

from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Final

import pytest

from verve.ai.llm.gateway import Gateway, gateway_from_settings
from verve.ai.llm.registry import ModelRegistry, load_registry
from verve.ai.llm.types import Tier
from verve.core.config import AppProfile, LlmMode, RecordSource, Settings

ANCHOR: Final = date(2026, 10, 26)
IN_USE: Final = (Tier.FAST, Tier.STRONG, Tier.EMBED, Tier.RERANK)
OFF_AS_COMMITTED: Final = (Tier.GUARD, Tier.SAFETY)


def with_enabled(registry: ModelRegistry, *tiers: Tier) -> ModelRegistry:
    models = dict(registry.models)
    for tier in tiers:
        for model_id in registry.tiers[tier]:
            models[model_id] = replace(models[model_id], enabled=True)
    return replace(registry, models=models)


def settings_for(tmp_path: Path, mode: LlmMode) -> Settings:
    return Settings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=ANCHOR,
        llm_mode=mode,
        llm_record_source=RecordSource.FAKE,
        llm_cassette_dir=tmp_path,
        llm_cassette_suite="unit",
    )


def test_the_guard_and_safety_tiers_are_off_in_the_fake_gateway() -> None:
    gateway = Gateway.fake()

    assert [gateway.tier_enabled(tier) for tier in OFF_AS_COMMITTED] == [False, False]
    assert all(gateway.tier_enabled(tier) for tier in IN_USE)


def test_the_fake_with_limits_reads_the_same_registry() -> None:
    gateway = Gateway.fake(limits=True)

    assert [gateway.tier_enabled(tier) for tier in OFF_AS_COMMITTED] == [False, False]


@pytest.mark.parametrize("mode", list(LlmMode))
async def test_the_guard_and_safety_tiers_are_off_in_every_mode(
    tmp_path: Path, mode: LlmMode
) -> None:
    gateway = gateway_from_settings(settings_for(tmp_path, mode), sessions=None, redis=None)
    try:
        assert [gateway.tier_enabled(tier) for tier in OFF_AS_COMMITTED] == [False, False]
        assert gateway.tier_enabled(Tier.STRONG)
    finally:
        await gateway.aclose()


def test_a_tier_is_on_once_the_registry_enables_one_of_its_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = with_enabled(load_registry(), Tier.GUARD)
    monkeypatch.setattr("verve.ai.llm.gateway.load_registry", lambda: registry)

    gateway = Gateway.fake()

    assert gateway.tier_enabled(Tier.GUARD)
    assert not gateway.tier_enabled(Tier.SAFETY)
