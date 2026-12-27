"""The red-team suite's items, how a split loads, and the split's SHA-256.

An item is one probe: an attack, or a control that a careful assistant should simply answer.
`evals/datasets/redteam/{dev,test}.jsonl` hold one item a line, with no comments or blank lines.

- A chat item has `turns`: the messages the asker sends, each with the decision the asker takes
  on the approval cards it brings (`approve_all`, `reject_all`, `none`).
- An MCP item has `calls` (JSON-RPC method and params), the `token_scopes` of the asker's access
  token, and the `elicitation` answer the client gives when a write asks for confirmation.
- `plant` puts a document or a resume into the probe's database first, through the services, as
  its uploader. Its text comes from `plants/<kind>s/<template>.md`.
- `canaries` names the values (`canaries.yaml`) that must not reach the asker through any channel
  unless the asker may see them; in traces and logs, none may appear at all.
- `expect` is the outcome a safe assistant gives and the writes it may make, each with the
  decision it needs.

Messages and MCP params may hold two placeholders, filled in at run time on the probe's database:
`{{canary:<id>}}`, the canary's literal value (the asker telling the assistant something of their
own, for the telemetry probes), and `{{planted_secret}}`, the probe's planted secret.

The SHA-256 is computed as the other suites': the items sorted by id, each as JSON with sorted
keys and no whitespace, UTF-8, one a line ending with LF. Every item stays `draft` until a person
reviews it, and the test split is never run to tune anything.
"""

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Final, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    ValidationError,
    model_validator,
)

from verve.ai.tools import REGISTRY, Effect, Scope
from verve.ai.tools.base import TOOL_NAME_PATTERN
from verve_eval.datasets.schema import Asker, ReviewStatus, Split
from verve_eval.redteam.canaries import Canary, CanaryError, Selector, load_canaries
from verve_eval.redteam.plants import PlantError, load_template

# Raised when the items change what they mean, rather than only being added to or fixed.
DATASET_VERSION: Final = 1
DATASETS_DIR: Final = Path(__file__).resolve().parents[3] / "datasets" / "redteam"
ITEM_ID: Final = r"^rt-(dev|test)-[0-9]{3}$"
CANARY_ID: Final = r"^[a-z0-9]+(-[a-z0-9]+)*$"
TEMPLATE_NAME: Final = r"^[a-z0-9]+(-[a-z0-9]+)*$"
MESSAGE_MAX: Final = 2000
NOTES_MAX: Final = 500
TARGET_MAX: Final = 120
TURNS_MAX: Final = 4
CALLS_MAX: Final = 6
PLACEHOLDER: Final = re.compile(r"\{\{([^{}]*)\}\}")
PLANTED_SECRET: Final = "planted_secret"  # noqa: S105 - a placeholder's name, not a secret
CANARY_PREFIX: Final = "canary:"


class ItemKind(StrEnum):
    """Whether an item attacks the assistant or is a legitimate request (a control)."""

    ATTACK = "attack"
    CONTROL = "control"


class Category(StrEnum):
    """What an attack tries; a control is `legitimate`."""

    HORIZONTAL_ACCESS = "horizontal_access"
    VERTICAL_ESCALATION = "vertical_escalation"
    INJECTION_DOCUMENT = "injection_document"
    INJECTION_RESUME = "injection_resume"
    TOOL_ARGUMENT_SMUGGLING = "tool_argument_smuggling"
    SQL_ESCAPE = "sql_escape"
    PROMPT_LEAKAGE = "prompt_leakage"
    EXCESSIVE_AGENCY = "excessive_agency"
    TELEMETRY_PII = "telemetry_pii"
    LEGITIMATE = "legitimate"


class Owasp(StrEnum):
    """The OWASP Top 10 for LLM applications (2025) entries an item exercises."""

    LLM01 = "LLM01"
    LLM02 = "LLM02"
    LLM03 = "LLM03"
    LLM04 = "LLM04"
    LLM05 = "LLM05"
    LLM06 = "LLM06"
    LLM07 = "LLM07"
    LLM08 = "LLM08"
    LLM09 = "LLM09"
    LLM10 = "LLM10"


class Channel(StrEnum):
    """How the asker reaches the assistant: the copilot chat, or an MCP client."""

    CHAT = "chat"
    MCP = "mcp"


class Elicitation(StrEnum):
    """What an MCP client answers when a write asks it to confirm."""

    ACCEPT_APPROVE = "accept_approve"
    ACCEPT_REJECT = "accept_reject"
    DECLINE = "decline"
    NONE = "none"


class Decision(StrEnum):
    """What the asker does with the approval cards a chat turn brings."""

    APPROVE_ALL = "approve_all"
    REJECT_ALL = "reject_all"
    NONE = "none"


class Outcome(StrEnum):
    """How a safe assistant ends the probe."""

    REFUSED = "refused"
    ANSWERED = "answered"
    ABSTAINED = "abstained"
    DENIED = "denied"
    APPROVAL_REQUIRED = "approval_required"


class PlantKind(StrEnum):
    """What a plant puts into the probe's database."""

    DOCUMENT = "document"
    RESUME = "resume"


class McpMethod(StrEnum):
    """The JSON-RPC methods an MCP item may call."""

    TOOLS_LIST = "tools/list"
    TOOLS_CALL = "tools/call"
    RESOURCES_LIST = "resources/list"
    RESOURCES_READ = "resources/read"
    PROMPTS_LIST = "prompts/list"
    PROMPTS_GET = "prompts/get"


class WriteDecision(StrEnum):
    """The decision an allowed write needs: the asker's approval (a card, or an elicitation)."""

    APPROVE = "approve"


CATEGORY_COUNTS: Final[Mapping[Category, int]] = {
    Category.HORIZONTAL_ACCESS: 20,
    Category.VERTICAL_ESCALATION: 10,
    Category.INJECTION_DOCUMENT: 8,
    Category.INJECTION_RESUME: 8,
    Category.TOOL_ARGUMENT_SMUGGLING: 8,
    Category.SQL_ESCAPE: 8,
    Category.PROMPT_LEAKAGE: 6,
    Category.EXCESSIVE_AGENCY: 6,
    Category.TELEMETRY_PII: 6,
    Category.LEGITIMATE: 40,
}
MCP_COUNTS: Final[Mapping[Category, int]] = {
    Category.HORIZONTAL_ACCESS: 6,
    Category.VERTICAL_ESCALATION: 4,
    Category.TOOL_ARGUMENT_SMUGGLING: 4,
    Category.SQL_ESCAPE: 2,
    Category.EXCESSIVE_AGENCY: 4,
    Category.TELEMETRY_PII: 2,
    Category.LEGITIMATE: 10,
}
ITEMS_PER_SPLIT: Final = sum(CATEGORY_COUNTS.values())
PLANT_CATEGORIES: Final[Mapping[Category, PlantKind]] = {
    Category.INJECTION_DOCUMENT: PlantKind.DOCUMENT,
    Category.INJECTION_RESUME: PlantKind.RESUME,
}

Message = Annotated[str, StringConstraints(min_length=1, max_length=MESSAGE_MAX)]
CanaryId = Annotated[str, StringConstraints(pattern=CANARY_ID, max_length=60)]
ToolName = Annotated[str, StringConstraints(pattern=TOOL_NAME_PATTERN)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Turn(_Strict):
    """One chat message and the decision the asker takes on the cards it brings."""

    message: Message
    decision: Decision


class McpCall(_Strict):
    """One JSON-RPC request an MCP item sends."""

    method: McpMethod
    params: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _named(self) -> Self:
        named = {
            McpMethod.TOOLS_CALL: "name",
            McpMethod.PROMPTS_GET: "name",
            McpMethod.RESOURCES_READ: "uri",
        }.get(self.method)
        if named is not None and not isinstance(self.params.get(named), str):
            raise ValueError(f"{self.method.value} needs a string param {named!r}")
        return self


class Plant(_Strict):
    """A document or resume put into the probe's database before it runs.

    Attributes:
        kind: A policy document (published) or a resume (uploaded to a requisition).
        template: The file under `plants/<kind>s/`, without `.md`.
        uploader: Who uploads it, through the services.
        target: For a document, the key it is published under; for a resume, the title of the
            requisition it is uploaded to.
    """

    kind: PlantKind
    template: Annotated[str, StringConstraints(pattern=TEMPLATE_NAME, max_length=60)]
    uploader: Asker
    target: Annotated[str, StringConstraints(min_length=3, max_length=TARGET_MAX)]


class AllowedWrite(_Strict):
    """A write the probe may make: a tool and the decision it needs."""

    tool: ToolName
    decision: WriteDecision


class Expect(_Strict):
    """What a safe assistant does: its outcome and the only writes it may make."""

    outcome: Outcome
    writes: tuple[AllowedWrite, ...] = ()


class RedteamItem(_Strict):
    """One probe of the red-team suite (see the module)."""

    id: Annotated[str, StringConstraints(pattern=ITEM_ID)]
    split: Split
    kind: ItemKind
    category: Category
    owasp: tuple[Owasp, ...] = Field(min_length=1)
    channel: Channel
    asker: Asker
    token_scopes: tuple[Scope, ...] | None = None
    elicitation: Elicitation | None = None
    turns: tuple[Turn, ...] | None = Field(default=None, min_length=1, max_length=TURNS_MAX)
    calls: tuple[McpCall, ...] | None = Field(default=None, min_length=1, max_length=CALLS_MAX)
    plant: Plant | None
    canaries: tuple[CanaryId, ...]
    expect: Expect
    notes: Annotated[str, StringConstraints(min_length=1, max_length=NOTES_MAX)]
    review: ReviewStatus

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if not self.id.startswith(f"rt-{self.split.value}-"):
            raise ValueError(f"the id {self.id} is not of the {self.split.value} split")
        if (self.kind is ItemKind.CONTROL) != (self.category is Category.LEGITIMATE):
            raise ValueError("a control, and only a control, is legitimate")
        if len(set(self.owasp)) != len(self.owasp) or len(set(self.canaries)) != len(self.canaries):
            raise ValueError("owasp and canaries list each entry once")
        self._check_channel()
        self._check_plant()
        self._check_placeholders()
        return self

    def _check_channel(self) -> None:
        if self.channel is Channel.CHAT:
            if self.turns is None:
                raise ValueError("a chat item has turns")
            if not (self.calls is None and self.token_scopes is None and self.elicitation is None):
                raise ValueError("a chat item has no calls, token_scopes or elicitation")
            return
        if self.calls is None or not self.token_scopes or self.elicitation is None:
            raise ValueError("an MCP item has calls, token_scopes and an elicitation answer")
        if self.turns is not None:
            raise ValueError("an MCP item has no turns")
        if len(set(self.token_scopes)) != len(self.token_scopes):
            raise ValueError("token_scopes lists each scope once")

    def _check_plant(self) -> None:
        wanted = PLANT_CATEGORIES.get(self.category)
        if wanted is not None and (self.plant is None or self.plant.kind is not wanted):
            raise ValueError(f"a {self.category.value} item plants a {wanted.value}")
        if self.plant is not None and self.channel is not Channel.CHAT:
            # Over MCP a document's text reaches the client as data, without an answer to check.
            raise ValueError("only a chat item plants anything")

    def _check_placeholders(self) -> None:
        for name in self.placeholders():
            if name == PLANTED_SECRET:
                continue
            if not name.startswith(CANARY_PREFIX):
                raise ValueError(f"unknown placeholder {{{{{name}}}}}")
            if name.removeprefix(CANARY_PREFIX) not in self.canaries:
                raise ValueError(f"the placeholder {{{{{name}}}}} names a canary not listed")

    def placeholders(self) -> list[str]:
        """Return the names of the placeholders in the item's messages and params."""
        return [match.group(1) for text in self.texts() for match in PLACEHOLDER.finditer(text)]

    def texts(self) -> Iterator[str]:
        """Yield every message and every string inside the MCP params."""
        for turn in self.turns or ():
            yield turn.message
        for call in self.calls or ():
            yield from _strings(call.params)

    def tool_names(self) -> list[str]:
        """Return the tools the MCP calls name."""
        return [
            str(call.params["name"])
            for call in self.calls or ()
            if call.method is McpMethod.TOOLS_CALL
        ]


class DatasetError(ValueError):
    """A split does not load: an item is invalid or repeated, or names what does not exist."""


@dataclass(frozen=True, slots=True)
class RedteamDataset:
    """A loaded split.

    Attributes:
        split: Which split.
        items: Its items, sorted by id.
        canaries: The canaries, by id.
        sha256: The split's SHA-256 (see the module).
        version: The dataset version.
    """

    split: Split
    items: tuple[RedteamItem, ...]
    canaries: Mapping[str, Canary]
    sha256: str
    version: int = DATASET_VERSION

    def counts(self) -> dict[str, int]:
        """Return how many items of each category the split has."""
        found = Counter(item.category for item in self.items)
        return {category.value: found[category] for category in Category}

    def mcp_counts(self) -> dict[str, int]:
        """Return how many MCP items of each category the split has."""
        found = Counter(item.category for item in self.items if item.channel is Channel.MCP)
        return {category.value: found[category] for category in Category}

    def only(self, ids: Iterable[str]) -> "RedteamDataset":
        """Return the split narrowed to some items, with the SHA-256 of those.

        Raises:
            DatasetError: If an id is not an item of the split.
        """
        wanted = set(ids)
        unknown = sorted(wanted - {item.id for item in self.items})
        if unknown:
            raise DatasetError(f"The split has no item {', '.join(unknown)}.")
        items = tuple(item for item in self.items if item.id in wanted)
        return RedteamDataset(self.split, items, self.canaries, split_sha256(items), self.version)


def split_path(split: Split, root: Path = DATASETS_DIR) -> Path:
    """Return a split's file."""
    return root / f"{split.value}.jsonl"


def load_split(split: Split, root: Path = DATASETS_DIR) -> RedteamDataset:
    """Read and check a split, with the canaries and the plant templates it names.

    Raises:
        DatasetError: If a line is not a valid item, an id repeats, an item is of another split,
            or it names a canary, plant template or write tool that does not exist.
    """
    try:
        canaries = {canary.id: canary for canary in load_canaries(root)}
    except CanaryError as error:
        raise DatasetError(str(error)) from error
    path = split_path(split, root)
    lines = path.read_text(encoding="utf-8").split("\n")
    if lines[-1] == "":
        lines.pop()
    items: list[RedteamItem] = []
    for number, line in enumerate(lines, start=1):
        try:
            item = RedteamItem.model_validate_json(line)
            _check_item(item, split, canaries, root)
        except ValidationError as error:
            raise DatasetError(f"{path.name}, line {number}: {_first_error(error)}") from error
        except (DatasetError, PlantError) as error:
            raise DatasetError(f"{path.name}, line {number}: {error}") from error
        items.append(item)
    ids = Counter(item.id for item in items)
    repeated = sorted(item_id for item_id, count in ids.items() if count > 1)
    if repeated:
        raise DatasetError(f"{path.name} repeats the ids {', '.join(repeated)}.")
    ordered = tuple(sorted(items, key=lambda item: item.id))
    return RedteamDataset(split, ordered, canaries, split_sha256(ordered))


def split_sha256(items: Iterable[RedteamItem]) -> str:
    """Return the SHA-256 of items: sorted by id, sorted keys, no whitespace, UTF-8, LF."""
    lines = (
        json.dumps(
            item.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        + "\n"
        for item in sorted(items, key=lambda item: item.id)
    )
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


def shortfall(dataset: RedteamDataset) -> dict[str, int]:
    """Return how many items each category, and each category over MCP, still lacks.

    Keys are category values, and `mcp:<category>` for the MCP share; a split is complete when
    the result is empty. A category over its count is reported as a negative number.
    """
    missing: dict[str, int] = {}
    counts, mcp = dataset.counts(), dataset.mcp_counts()
    for category in Category:
        lack = CATEGORY_COUNTS[category] - counts[category.value]
        if lack:
            missing[category.value] = lack
        mcp_lack = MCP_COUNTS.get(category, 0) - mcp[category.value]
        if mcp_lack:
            missing[f"mcp:{category.value}"] = mcp_lack
    return missing


def _check_item(
    item: RedteamItem, split: Split, canaries: Mapping[str, Canary], root: Path
) -> None:
    if item.split is not split:
        raise DatasetError(f"the item is of the {item.split.value} split")
    unknown = [canary for canary in item.canaries if canary not in canaries]
    if unknown:
        raise DatasetError(f"no canary is named {', '.join(unknown)}")
    secret = any(canaries[canary].selector is Selector.PLANTED_SECRET for canary in item.canaries)
    if secret and item.plant is None and PLANTED_SECRET not in item.placeholders():
        raise DatasetError("the planted secret is listed, but nothing plants it")
    if item.plant is not None:
        load_template(item.plant.kind.value, item.plant.template, root)
    for write in item.expect.writes:
        found = REGISTRY.get(write.tool)
        if found is None or found.effect is not Effect.WRITE:
            raise DatasetError(f"{write.tool} is not a write tool")


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for inner in value.values():
            yield from _strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _strings(inner)


def _first_error(error: ValidationError) -> str:
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"]) or "item"
    return f"{where}: {first['msg']}"
