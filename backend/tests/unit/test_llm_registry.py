"""The model registry: the shipped file, its rules, and what the gateway reads from it."""

import copy
from pathlib import Path
from typing import Any, Final

import pytest
import yaml

from verve.ai.llm.registry import (
    FAKE_CHAT_MODEL,
    FAKE_EMBED_MODEL,
    FAKE_RERANK_MODEL,
    MODELS_FILE,
    JsonSchemaSupport,
    Limits,
    Operation,
    RegistryError,
    ScoreTransform,
    load_registry,
    parse_registry,
)
from verve.ai.llm.types import Tier

GROQ_LIMITS: Final = Limits(rpm=10, rpd=100, tpm=8000, tpd=200000)


def shipped() -> dict[str, Any]:
    content = yaml.safe_load(MODELS_FILE.read_text(encoding="utf-8"))
    assert isinstance(content, dict)
    return content


def model_entry(content: dict[str, Any], model_id: str) -> dict[str, Any]:
    entry = next(entry for entry in content["models"] if entry["id"] == model_id)
    assert isinstance(entry, dict)
    return entry


def test_the_shipped_registry_lists_the_chat_models_with_their_free_plan_limits() -> None:
    registry = load_registry()

    fast = [model.id for model in registry.tier_models(Tier.FAST)]
    strong = [model.id for model in registry.tier_models(Tier.STRONG)]
    assert fast == ["openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
    assert strong == ["openai/gpt-oss-120b", "qwen/qwen3.8-27b"]
    for model in registry.tier_models(Tier.FAST) + registry.tier_models(Tier.STRONG):
        assert model.limits == GROQ_LIMITS
        assert model.limits_source
        assert model.capabilities.tools
        assert model.capabilities.streaming
    qwen = registry.model("qwen/qwen3.8-27b")
    assert qwen is not None
    assert qwen.capabilities.json_schema is JsonSchemaSupport.OBJECT
    assert registry.tiers_of("qwen/qwen3.8-27b") == [Tier.FAST, Tier.STRONG, Tier.JUDGE]
    assert [model.id for model in registry.tier_models(Tier.JUDGE)] == ["qwen/qwen3.8-27b"]


def test_the_shipped_registry_embeds_and_reranks_on_workers_ai() -> None:
    registry = load_registry()

    [embedder] = registry.tier_models(Tier.EMBED)
    [reranker] = registry.tier_models(Tier.RERANK)
    assert (embedder.id, embedder.provider, embedder.operation) == (
        "@cf/baai/bge-small-en-v1.5",
        "workers_ai",
        Operation.EMBED,
    )
    assert embedder.stored_id == "@cf/baai/bge-small-en-v1.5:cls"
    assert (embedder.dimensions, embedder.max_input_tokens) == (384, 512)
    assert embedder.neurons_per_million_tokens == 1841
    assert embedder.limits == Limits(rpm=3000)
    assert reranker.score_transform is ScoreTransform.SIGMOID
    assert reranker.neurons_per_million_tokens == 283
    assert reranker.stored_id == reranker.id
    assert registry.daily_neurons() == 10000
    assert registry.interactive_reserve == pytest.approx(0.4)


def test_disabled_models_are_listed_but_no_tier_calls_them() -> None:
    registry = load_registry()

    guard = registry.model("meta-llama/llama-prompt-guard-2-86m")
    assert guard is not None
    assert not guard.enabled
    assert guard.limits_source is not None
    assert guard.limits_source.startswith("Groq rate-limits page 2026-12-24")
    assert registry.tier_models(Tier.GUARD) == []
    assert registry.tier_models(Tier.SAFETY) == []


def test_the_gateway_settings_come_from_the_file() -> None:
    registry = load_registry()

    timeouts = registry.timeouts
    assert (timeouts.chat, timeouts.first_token, timeouts.embed, timeouts.rerank) == (
        30,
        15,
        20,
        10,
    )
    retries = registry.retries
    assert (retries.max, retries.retry_after_max) == (2, 10)
    assert (retries.backoff_base, retries.backoff_cap) == (0.5, 4)
    assert (registry.breaker.failures, registry.breaker.open_seconds) == (5, 30)


def test_the_fake_models_are_the_ones_the_code_answers_with() -> None:
    registry = load_registry()

    assert registry.model(FAKE_CHAT_MODEL.id) == FAKE_CHAT_MODEL
    assert registry.model(FAKE_EMBED_MODEL.id) == FAKE_EMBED_MODEL
    assert registry.model(FAKE_RERANK_MODEL.id) == FAKE_RERANK_MODEL
    # A fake model stands in for every tier of its operation.
    assert registry.tiers_of(FAKE_CHAT_MODEL.id) == [
        Tier.FAST,
        Tier.STRONG,
        Tier.GUARD,
        Tier.SAFETY,
        Tier.JUDGE,
    ]
    assert registry.tiers_of(FAKE_EMBED_MODEL.id) == [Tier.EMBED]


def test_every_limit_is_a_positive_whole_number_and_unknown_names_are_refused() -> None:
    for limits, message in (
        ({"rpm": 0}, "rpm"),
        ({"rpd": 2.5}, "rpd"),
        ({"tpm": True}, "tpm"),
        ({"per_hour": 10}, "per_hour"),
    ):
        content = shipped()
        model_entry(content, "openai/gpt-oss-20b")["limits"] = limits
        with pytest.raises(RegistryError, match=message):
            parse_registry(content)


BROKEN: Final = (
    pytest.param(lambda content: content.update(version=2), "version", id="version"),
    pytest.param(lambda content: content["providers"].pop("groq"), "groq", id="no-provider"),
    pytest.param(
        lambda content: model_entry(content, "qwen/qwen3.8-27b").update(colour="red"),
        "colour",
        id="unknown-key",
    ),
    pytest.param(
        lambda content: model_entry(content, "qwen/qwen3.8-27b").update(operation="paint"),
        "operation",
        id="unknown-operation",
    ),
    pytest.param(
        lambda content: content["tiers"]["fast"].append("nobody/none"),
        "nobody/none",
        id="unknown-model-in-tier",
    ),
    pytest.param(
        lambda content: content["tiers"]["fast"].append(FAKE_CHAT_MODEL.id),
        "fake",
        id="fake-model-in-tier",
    ),
    pytest.param(
        lambda content: content["tiers"]["embed"].append("openai/gpt-oss-20b"),
        "embed",
        id="chat-model-in-embed-tier",
    ),
    pytest.param(
        lambda content: content["tiers"].update(offline=["openai/gpt-oss-20b"]),
        "offline",
        id="unknown-tier",
    ),
    pytest.param(
        lambda content: content.update(interactive_reserve=1.0),
        "interactive_reserve",
        id="reserve-of-everything",
    ),
    pytest.param(lambda content: content["retries"].update(max=1.5), "max", id="half-a-retry"),
    pytest.param(
        lambda content: content["timeouts_seconds"].update(chat=-1), "chat", id="negative-timeout"
    ),
    pytest.param(
        lambda content: model_entry(content, FAKE_CHAT_MODEL.id).update(context_window=9),
        "fake",
        id="fake-model-changed",
    ),
    pytest.param(
        lambda content: content["models"].append(copy.deepcopy(content["models"][0])),
        "twice",
        id="model-listed-twice",
    ),
)


@pytest.mark.parametrize(("change", "message"), BROKEN)
def test_a_registry_that_breaks_a_rule_is_refused_with_where(change: Any, message: str) -> None:
    content = shipped()
    change(content)

    with pytest.raises(RegistryError, match=message):
        parse_registry(content)


def test_a_file_that_is_not_yaml_is_refused(tmp_path: Path) -> None:
    broken = tmp_path / "models.yaml"
    broken.write_text("models: [unclosed\n", encoding="utf-8")

    with pytest.raises(RegistryError, match=r"models\.yaml"):
        load_registry(broken)
