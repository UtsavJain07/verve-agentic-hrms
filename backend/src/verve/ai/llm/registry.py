"""The models the gateway may call: what each does, through which provider, within which limits.

`models.yaml`, next to this module, is the registry: the providers, the models with their limits,
capabilities and prices, the tiers a call picks from, the share of every daily limit kept for
interactive calls, and the gateway's timeouts, retries and breaker. `load_registry` reads and
checks it once at startup; a mistake in it stops the process with a message naming the entry.

The fake provider's three models are always listed: `fake/extractive-v1` (chat),
`fake/hash-384-v1` (384-dimensional embeddings) and `fake/lexical-v1` (rerank scores).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

import yaml

from verve.ai.llm.types import MODEL_ID_MAX, Tier

MODELS_FILE: Final = Path(__file__).resolve().parent / "models.yaml"
REGISTRY_VERSION: Final = 1
LIMIT_NAMES: Final = ("rpm", "rpd", "tpm", "tpd")


class Operation(StrEnum):
    """What a model does."""

    CHAT = "chat"
    EMBED = "embed"
    RERANK = "rerank"


class JsonSchemaSupport(StrEnum):
    """How a chat model takes a response schema.

    `strict` takes the schema itself and keeps to it; `object` only promises a JSON object, so
    the schema goes into the system message; `none` takes neither.
    """

    STRICT = "strict"
    OBJECT = "object"
    NONE = "none"


class ScoreTransform(StrEnum):
    """How a reranker's raw scores become scores from 0 to 1."""

    NONE = "none"
    SIGMOID = "sigmoid"


class RegistryError(ValueError):
    """The registry file is not valid; the message names the entry."""


@dataclass(frozen=True, slots=True)
class Limits:
    """A model's limits per minute and per day; `None` where the provider sets none.

    Attributes:
        rpm: Requests per minute.
        rpd: Requests per day.
        tpm: Tokens per minute.
        tpd: Tokens per day.
    """

    rpm: int | None = None
    rpd: int | None = None
    tpm: int | None = None
    tpd: int | None = None

    def as_dict(self) -> dict[str, int]:
        """Return the limits that are set, by name (`rpm`, `rpd`, `tpm`, `tpd`)."""
        values = {"rpm": self.rpm, "rpd": self.rpd, "tpm": self.tpm, "tpd": self.tpd}
        return {name: value for name, value in values.items() if value is not None}


@dataclass(frozen=True, slots=True)
class Capabilities:
    """What a chat model can do besides answering in text.

    Attributes:
        tools: Whether it calls tools.
        json_schema: How it takes a response schema.
        streaming: Whether it streams its answer.
    """

    tools: bool = False
    json_schema: JsonSchemaSupport = JsonSchemaSupport.NONE
    streaming: bool = False


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    """A provider of models.

    Attributes:
        name: Its name, such as `groq`, `workers_ai` or `fake`.
        kind: How it is called: `openai_compatible`, `workers_ai` or `fake`.
        base_url: Where its API is; `None` for the fake provider. Workers AI's holds an
            `{account_id}` placeholder, filled in only when a request is sent.
        daily_neurons: The account's neurons a day across all its models, for Workers AI.
    """

    name: str
    kind: str
    base_url: str | None = None
    daily_neurons: int | None = None


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """A model the gateway may call.

    Attributes:
        id: The provider's id for it, such as `openai/gpt-oss-120b`.
        provider: The name of its provider.
        operation: What it does.
        limits: Its limits.
        limits_source: Where the limits come from, with the date they were read.
        enabled: Whether its tiers may use it.
        context_window: The most tokens it reads (chat models).
        capabilities: What it can do besides plain text (chat models).
        reasoning_effort: The reasoning effort asked for, for models that take one.
        dimensions: The length of its vectors (embedding models).
        pooling: How token vectors become one vector, such as `cls` (embedding models).
        max_input_tokens: The most tokens of one text it reads (embedding and rerank models).
        neurons_per_million_tokens: What it costs in Workers AI neurons.
        score_transform: How its raw scores become scores from 0 to 1 (rerank models).
        price_per_million_usd: The paid plan's price, for the cost-equivalent; `None` if unknown.
    """

    id: str
    provider: str
    operation: Operation
    limits: Limits = field(default_factory=Limits)
    limits_source: str | None = None
    enabled: bool = True
    context_window: int | None = None
    capabilities: Capabilities = field(default_factory=Capabilities)
    reasoning_effort: str | None = None
    dimensions: int | None = None
    pooling: str | None = None
    max_input_tokens: int | None = None
    neurons_per_million_tokens: float | None = None
    score_transform: ScoreTransform = ScoreTransform.NONE
    price_per_million_usd: float | None = None

    @property
    def stored_id(self) -> str:
        """The id its vectors are stored and recorded under: the model's, with its pooling.

        Vectors pooled differently cannot be compared, so `@cf/baai/bge-small-en-v1.5` with
        `cls` pooling is stored as `@cf/baai/bge-small-en-v1.5:cls`.
        """
        return self.id if self.pooling is None else f"{self.id}:{self.pooling}"


@dataclass(frozen=True, slots=True)
class Timeouts:
    """Seconds each operation may take.

    Attributes:
        chat: A whole chat answer.
        first_token: The first piece of a streamed answer.
        embed: One embedding call.
        rerank: One rerank call.
    """

    chat: float = 30.0
    first_token: float = 15.0
    embed: float = 20.0
    rerank: float = 10.0


@dataclass(frozen=True, slots=True)
class RetrySettings:
    """How failed attempts are tried again.

    Attributes:
        max: The most retries of one model, after the first attempt.
        retry_after_max: The longest `retry-after` waited for on the same model; a longer one
            moves to the next model.
        backoff_base: The first backoff, in seconds, before jitter.
        backoff_cap: The longest backoff, in seconds, before jitter.
    """

    max: int = 2
    retry_after_max: float = 10.0
    backoff_base: float = 0.5
    backoff_cap: float = 4.0


@dataclass(frozen=True, slots=True)
class BreakerSettings:
    """When a model endpoint's circuit breaker opens, and for how long.

    Attributes:
        failures: Consecutive failures that open it.
        open_seconds: How long it stays open before one probe may go through.
    """

    failures: int = 5
    open_seconds: float = 30.0


FAKE_PROVIDER: Final = ProviderSpec(name="fake", kind="fake")
FAKE_CHAT_MODEL: Final = ModelSpec(
    id="fake/extractive-v1",
    provider="fake",
    operation=Operation.CHAT,
    capabilities=Capabilities(tools=True, json_schema=JsonSchemaSupport.STRICT, streaming=True),
)
FAKE_EMBED_MODEL: Final = ModelSpec(
    id="fake/hash-384-v1", provider="fake", operation=Operation.EMBED, dimensions=384
)
FAKE_RERANK_MODEL: Final = ModelSpec(
    id="fake/lexical-v1", provider="fake", operation=Operation.RERANK
)
# The tiers each fake model stands in for, in `fake` mode.
FAKE_TIERS: Final[Mapping[str, tuple[Tier, ...]]] = {
    FAKE_CHAT_MODEL.id: (Tier.FAST, Tier.STRONG, Tier.GUARD, Tier.SAFETY, Tier.JUDGE),
    FAKE_EMBED_MODEL.id: (Tier.EMBED,),
    FAKE_RERANK_MODEL.id: (Tier.RERANK,),
}
FAKE_MODELS: Final = {
    Operation.CHAT: FAKE_CHAT_MODEL,
    Operation.EMBED: FAKE_EMBED_MODEL,
    Operation.RERANK: FAKE_RERANK_MODEL,
}
# What each tier's models do.
TIER_OPERATIONS: Final = {
    Tier.FAST: Operation.CHAT,
    Tier.STRONG: Operation.CHAT,
    Tier.GUARD: Operation.CHAT,
    Tier.SAFETY: Operation.CHAT,
    Tier.JUDGE: Operation.CHAT,
    Tier.EMBED: Operation.EMBED,
    Tier.RERANK: Operation.RERANK,
}


@dataclass(frozen=True, slots=True)
class ModelRegistry:
    """The registry: providers, models and tiers, and the gateway's settings.

    Attributes:
        providers: The providers, by name.
        models: The models, by id, in the file's order.
        tiers: Each tier's models, by id, in the order they are tried.
        interactive_reserve: The share of every daily limit that background and eval calls
            leave for interactive ones.
        timeouts: Seconds each operation may take.
        retries: How failed attempts are tried again.
        breaker: When a model endpoint's circuit breaker opens.
    """

    providers: Mapping[str, ProviderSpec]
    models: Mapping[str, ModelSpec]
    tiers: Mapping[Tier, tuple[str, ...]]
    interactive_reserve: float = 0.4
    timeouts: Timeouts = field(default_factory=Timeouts)
    retries: RetrySettings = field(default_factory=RetrySettings)
    breaker: BreakerSettings = field(default_factory=BreakerSettings)

    def model(self, model_id: str) -> ModelSpec | None:
        """Return the model with this id, or `None` when the registry does not list it."""
        return self.models.get(model_id)

    def tier_models(self, tier: Tier) -> list[ModelSpec]:
        """Return the enabled models of a tier, in the order they are tried."""
        models = (self.models[model_id] for model_id in self.tiers.get(tier, ()))
        return [model for model in models if model.enabled]

    def tiers_of(self, model_id: str) -> list[Tier]:
        """Return the tiers a model serves (for a fake model, those it stands in for)."""
        if model_id in FAKE_TIERS:
            return list(FAKE_TIERS[model_id])
        return [tier for tier, members in self.tiers.items() if model_id in members]

    def daily_neurons(self) -> int | None:
        """Return the neurons a day of the provider that counts them, if any does."""
        limits = [spec.daily_neurons for spec in self.providers.values() if spec.daily_neurons]
        return limits[0] if limits else None


def load_registry(path: Path = MODELS_FILE) -> ModelRegistry:
    """Read and check the registry file.

    Args:
        path: The file; the package's `models.yaml` when omitted.

    Returns:
        The registry.

    Raises:
        RegistryError: If the file cannot be read or breaks a rule; the message says where.
    """
    try:
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise RegistryError(f"The model registry {path.name} cannot be read.") from exc
    return parse_registry(content)


def parse_registry(content: object) -> ModelRegistry:
    """Check a registry's parsed YAML and build the registry from it.

    Args:
        content: The YAML document, parsed.

    Returns:
        The registry.

    Raises:
        RegistryError: If the document breaks a rule; the message says where.
    """
    document = _mapping(content, "the registry")
    if document.get("version") != REGISTRY_VERSION:
        raise RegistryError(f"The registry's version must be {REGISTRY_VERSION}.")
    providers = {
        name: _provider(str(name), entry)
        for name, entry in _mapping(document.get("providers"), "providers").items()
    }
    models: dict[str, ModelSpec] = {}
    for entry in _sequence(document.get("models"), "models"):
        model = _model(entry, providers)
        if model.id in models:
            raise RegistryError(f"The model {model.id} is listed twice.")
        models[model.id] = model
    for fake in FAKE_MODELS.values():
        if models.get(fake.id) != fake:
            raise RegistryError(f"The fake model {fake.id} must be listed as the code defines it.")
    tiers = _tiers(document.get("tiers"), models)
    reserve = _number(document.get("interactive_reserve", 0.4), "interactive_reserve")
    if not 0 <= reserve < 1:
        raise RegistryError("interactive_reserve must be at least 0 and below 1.")
    return ModelRegistry(
        providers=providers,
        models=models,
        tiers=tiers,
        interactive_reserve=reserve,
        timeouts=_timeouts(document.get("timeouts_seconds")),
        retries=_retries(document.get("retries")),
        breaker=_breaker(document.get("breaker")),
    )


def _provider(name: str, entry: object) -> ProviderSpec:
    values = _mapping(entry, f"the provider {name}")
    _only(values, {"kind", "base_url", "daily_neurons"}, f"the provider {name}")
    kind = values.get("kind")
    if kind not in {"openai_compatible", "workers_ai", "fake"}:
        raise RegistryError(f"The provider {name} has an unknown kind.")
    base_url = values.get("base_url")
    if (base_url is None) != (kind == "fake") or (
        base_url is not None and not str(base_url).startswith("https://")
    ):
        raise RegistryError(f"The provider {name} needs an https base_url (the fake one none).")
    neurons = values.get("daily_neurons")
    return ProviderSpec(
        name=name,
        kind=str(kind),
        base_url=None if base_url is None else str(base_url),
        daily_neurons=None if neurons is None else _whole(neurons, f"{name}.daily_neurons"),
    )


MODEL_KEYS: Final = frozenset(
    {
        "id",
        "provider",
        "operation",
        "limits",
        "limits_source",
        "enabled",
        "context_window",
        "capabilities",
        "reasoning_effort",
        "dimensions",
        "pooling",
        "max_input_tokens",
        "neurons_per_million_tokens",
        "score_transform",
        "price_per_million_usd",
    }
)


def _model(entry: object, providers: Mapping[str, ProviderSpec]) -> ModelSpec:
    values = _mapping(entry, "a model")
    model_id = values.get("id")
    if not isinstance(model_id, str) or not 1 <= len(model_id) <= MODEL_ID_MAX:
        raise RegistryError(f"Every model needs an id of 1 to {MODEL_ID_MAX} characters.")
    where = f"the model {model_id}"
    _only(values, MODEL_KEYS, where)
    provider = values.get("provider")
    if provider not in providers:
        raise RegistryError(f"{where} names an unknown provider, {provider}.")
    try:
        operation = Operation(values.get("operation", Operation.CHAT))
        capabilities = _capabilities(values.get("capabilities"), where)
        transform = ScoreTransform(values.get("score_transform", ScoreTransform.NONE))
    except ValueError as exc:
        unknown = f"{where} has an unknown operation, schema support or score transform."
        raise RegistryError(unknown) from exc
    enabled = values.get("enabled", True)
    if not isinstance(enabled, bool):
        raise RegistryError(f"{where}: enabled must be true or false.")
    return ModelSpec(
        id=model_id,
        provider=str(provider),
        operation=operation,
        limits=Limits(**_positive_numbers(values.get("limits"), Limits, f"{where}.limits")),
        limits_source=_text(values.get("limits_source"), f"{where}.limits_source"),
        enabled=enabled,
        context_window=_optional_whole(values.get("context_window"), f"{where}.context_window"),
        capabilities=capabilities,
        reasoning_effort=_text(values.get("reasoning_effort"), f"{where}.reasoning_effort"),
        dimensions=_optional_whole(values.get("dimensions"), f"{where}.dimensions"),
        pooling=_text(values.get("pooling"), f"{where}.pooling"),
        max_input_tokens=_optional_whole(
            values.get("max_input_tokens"), f"{where}.max_input_tokens"
        ),
        neurons_per_million_tokens=_optional_number(
            values.get("neurons_per_million_tokens"), f"{where}.neurons_per_million_tokens"
        ),
        score_transform=transform,
        price_per_million_usd=_optional_number(
            values.get("price_per_million_usd"), f"{where}.price_per_million_usd"
        ),
    )


def _capabilities(entry: object, where: str) -> Capabilities:
    if entry is None:
        return Capabilities()
    values = _mapping(entry, f"{where}.capabilities")
    _only(values, {"tools", "json_schema", "streaming"}, f"{where}.capabilities")
    tools, streaming = values.get("tools", False), values.get("streaming", False)
    if not isinstance(tools, bool) or not isinstance(streaming, bool):
        raise RegistryError(f"{where}: tools and streaming must be true or false.")
    schema = JsonSchemaSupport(values.get("json_schema", JsonSchemaSupport.NONE))
    return Capabilities(tools=tools, json_schema=schema, streaming=streaming)


def _tiers(entry: object, models: Mapping[str, ModelSpec]) -> dict[Tier, tuple[str, ...]]:
    tiers: dict[Tier, tuple[str, ...]] = {}
    for name, members in _mapping(entry, "tiers").items():
        try:
            tier = Tier(name)
        except ValueError as exc:
            raise RegistryError(f"The tier {name} is not known.") from exc
        ids = tuple(str(member) for member in _sequence(members, f"the tier {tier}"))
        for model_id in ids:
            model = models.get(model_id)
            if model is None or model.operation is not TIER_OPERATIONS[tier]:
                raise RegistryError(f"The tier {tier} lists {model_id}, which cannot serve it.")
            if model.provider == FAKE_PROVIDER.name:
                raise RegistryError(f"The tier {tier} lists a fake model; fake mode needs none.")
        tiers[tier] = ids
    return tiers


def _timeouts(entry: object) -> Timeouts:
    return Timeouts(**_positive_numbers(entry, Timeouts, "timeouts_seconds", whole=set()))


def _retries(entry: object) -> RetrySettings:
    return RetrySettings(**_positive_numbers(entry, RetrySettings, "retries", whole={"max"}))


def _breaker(entry: object) -> BreakerSettings:
    return BreakerSettings(
        **_positive_numbers(entry, BreakerSettings, "breaker", whole={"failures"})
    )


def _positive_numbers(
    entry: object, kind: type[Any], where: str, *, whole: set[str] | None = None
) -> dict[str, Any]:
    """Return a mapping's values as positive numbers, keyed by the dataclass fields they set.

    Args:
        entry: The mapping, or `None` for the dataclass's defaults.
        kind: The dataclass whose fields the keys must be.
        where: Where the mapping is, for the error message.
        whole: The fields that take whole numbers; `None` for every field.
    """
    if entry is None:
        return {}
    values = _mapping(entry, where)
    _only(values, set(kind.__dataclass_fields__), where)
    numbers: dict[str, Any] = {}
    for name, value in values.items():
        if whole is None or name in whole:
            numbers[str(name)] = _whole(value, f"{where}.{name}")
        else:
            numbers[str(name)] = _number(value, f"{where}.{name}")
    for name, number in numbers.items():
        if number <= 0:
            raise RegistryError(f"{where}.{name} must be positive.")
    return numbers


def _mapping(entry: object, where: str) -> Mapping[str, Any]:
    if not isinstance(entry, Mapping):
        raise RegistryError(f"{where} must be a mapping.")
    return entry


def _sequence(entry: object, where: str) -> Sequence[Any]:
    if not isinstance(entry, list):
        raise RegistryError(f"{where} must be a list.")
    return entry


def _only(values: Mapping[str, Any], allowed: set[str] | frozenset[str], where: str) -> None:
    unknown = sorted(str(key) for key in values if key not in allowed)
    if unknown:
        raise RegistryError(f"{where} has unknown keys: {', '.join(unknown)}.")


def _number(value: object, where: str) -> float:
    # A YAML boolean is an int in Python; it is never a number here.
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise RegistryError(f"{where} must be a number.")
    return float(value)


def _whole(value: object, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise RegistryError(f"{where} must be a positive whole number.")
    return value


def _optional_whole(value: object, where: str) -> int | None:
    return None if value is None else _whole(value, where)


def _optional_number(value: object, where: str) -> float | None:
    if value is None:
        return None
    number = _number(value, where)
    if number < 0:
        raise RegistryError(f"{where} must not be negative.")
    return number


def _text(value: object, where: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise RegistryError(f"{where} must be a text.")
    return value
