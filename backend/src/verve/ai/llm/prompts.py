"""The prompt registry: prompts are files, rendered by id and version, hashed on every call.

A prompt is `backend/src/verve/ai/prompts/<id>.md`, its file name its id plus `.md`:

    ---
    id: knowledge.answer
    version: 1
    tier: strong
    purpose: answer
    variables: [question, sources]
    description: Answers a question from numbered policy sources, citing each sentence.
    ---
    [system]
    You answer questions about company policy from the sources below only.
    [user]
    Question: {{question}}

    Sources:
    {{sources}}

The rules, checked when the registry loads (at startup):

- The file is UTF-8 and starts with a line `---`; the front matter, up to the next line `---`,
  is a YAML mapping with exactly the keys `id` (equal to the file's name without `.md`; lower-case
  words joined by `.`, `_` or `-`), `version` (a whole number, 1 or more), `tier` and `purpose`
  (values of `Tier` and `Purpose`), `variables` (a list of distinct names, `[a-z][a-z0-9_]*`,
  maybe empty) and `description` (a line of text).
- The rest is one or more message blocks. A block starts with a line that is exactly `[system]`,
  `[user]` or `[assistant]` and runs to the next such line; its blank lines at either end are
  dropped and it must keep some text. Only blank lines may come before the first block.
- `{{name}}` places a variable's value. Every placeholder names a declared variable, and every
  declared variable is placed at least once. Values go in as they are, in one pass, so a value
  that itself holds `{{...}}` is never expanded.

`render(PromptRef(id, version, variables))` raises `PromptError` for an unknown id, a version
other than the file's, a missing variable or one the prompt does not declare. The SHA-256 of the
file's bytes is part of every call's ledger row and of its recording's digest, so changing a
prompt forces a new recording.
"""

import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import yaml

from verve.ai.llm.errors import PromptError
from verve.ai.llm.types import Message, MessageRole, PromptRef, Purpose, Tier

PROMPTS_DIR: Final = Path(__file__).resolve().parent.parent / "prompts"
PROMPT_SUFFIX: Final = ".md"
FRONT_MATTER_FENCE: Final = "---"
FRONT_MATTER_KEYS: Final = frozenset(
    {"id", "version", "tier", "purpose", "variables", "description"}
)
PROMPT_ID: Final = re.compile(r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")
VARIABLE_NAME: Final = re.compile(r"^[a-z][a-z0-9_]*$")
PLACEHOLDER: Final = re.compile(r"\{\{([^{}]*)\}\}")
BLOCK_MARKERS: Final = {f"[{role.value}]": role for role in MessageRole}


@dataclass(frozen=True, slots=True)
class PromptTemplate:
    """One prompt file, checked.

    Attributes:
        id: The prompt's id.
        version: Its version.
        tier: The tier it is written for.
        purpose: What it is for.
        variables: The names its placeholders take.
        description: What it does.
        blocks: Its messages, with their placeholders.
        sha256: The SHA-256 of the file's bytes, in hex.
    """

    id: str
    version: int
    tier: Tier
    purpose: Purpose
    variables: tuple[str, ...]
    description: str
    blocks: tuple[tuple[MessageRole, str], ...]
    sha256: str


@dataclass(frozen=True, slots=True)
class RenderedPrompt:
    """A prompt with its variables placed.

    Attributes:
        messages: Its messages, in the file's order.
        prompt_sha256: The SHA-256 of the prompt's file, in hex.
    """

    messages: tuple[Message, ...]
    prompt_sha256: str


class PromptRegistry:
    """The prompts a gateway may render, by id.

    Args:
        templates: The prompts; no two may share an id.

    Raises:
        PromptError: If two prompts share an id.
    """

    def __init__(self, templates: Iterable[PromptTemplate] = ()) -> None:
        self._templates: dict[str, PromptTemplate] = {}
        for template in templates:
            if template.id in self._templates:
                raise PromptError(f"Two prompts have the id {template.id}.")
            self._templates[template.id] = template

    @classmethod
    def load(cls, folder: Path = PROMPTS_DIR) -> "PromptRegistry":
        """Read and check every prompt file of a folder; a missing folder holds no prompt.

        Raises:
            PromptError: If a file breaks a rule; the message names the file.
        """
        if not folder.is_dir():
            return cls()
        files = sorted(folder.glob(f"*{PROMPT_SUFFIX}"))
        return cls(parse_prompt(path.read_bytes(), path.name) for path in files)

    def ids(self) -> list[str]:
        """Return the prompts' ids, sorted."""
        return sorted(self._templates)

    def template(self, prompt_id: str) -> PromptTemplate:
        """Return the prompt with this id.

        Raises:
            PromptError: If there is none.
        """
        template = self._templates.get(prompt_id)
        if template is None:
            raise PromptError(f"There is no prompt {prompt_id}.")
        return template

    def render(self, ref: PromptRef) -> RenderedPrompt:
        """Return the prompt's messages with the reference's variables placed.

        Raises:
            PromptError: If the prompt is unknown, its version is not the reference's, or a
                variable is missing or not one the prompt declares.
        """
        template = self.template(ref.id)
        if ref.version != template.version:
            raise PromptError(
                f"The prompt {ref.id} is at version {template.version}, not {ref.version}."
            )
        _check_variables(template, ref.variables)
        messages = tuple(
            Message(role=role, content=_place(text, ref.variables))
            for role, text in template.blocks
        )
        return RenderedPrompt(messages=messages, prompt_sha256=template.sha256)


def parse_prompt(content: bytes, name: str) -> PromptTemplate:
    """Read and check one prompt file.

    Args:
        content: The file's bytes.
        name: The file's name, such as `knowledge.answer.md`.

    Returns:
        The prompt.

    Raises:
        PromptError: If the file breaks a rule; the message names the file.
    """
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PromptError(f"{name} is not UTF-8.") from exc
    lines = text.splitlines()
    if not lines or lines[0] != FRONT_MATTER_FENCE or FRONT_MATTER_FENCE not in lines[1:]:
        raise PromptError(f"{name} does not start with front matter between --- lines.")
    end = lines.index(FRONT_MATTER_FENCE, 1)
    meta = _front_matter("\n".join(lines[1:end]), name)
    blocks = _blocks(lines[end + 1 :], name)
    variables = _variable_names(meta["variables"], name)
    _check_placeholders(blocks, variables, name)
    return PromptTemplate(
        id=meta["id"],
        version=meta["version"],
        tier=meta["tier"],
        purpose=meta["purpose"],
        variables=variables,
        description=meta["description"],
        blocks=blocks,
        sha256=hashlib.sha256(content).hexdigest(),
    )


def _front_matter(text: str, name: str) -> dict[str, Any]:
    try:
        meta = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise PromptError(f"{name}'s front matter is not YAML.") from exc
    if not isinstance(meta, dict) or set(meta) != FRONT_MATTER_KEYS:
        keys = ", ".join(sorted(FRONT_MATTER_KEYS))
        raise PromptError(f"{name}'s front matter must have exactly the keys {keys}.")
    prompt_id = meta["id"]
    if not isinstance(prompt_id, str) or not PROMPT_ID.match(prompt_id):
        raise PromptError(f"{name}'s id must be lower-case words joined by '.', '_' or '-'.")
    if f"{prompt_id}{PROMPT_SUFFIX}" != name:
        raise PromptError(f"{name} must be named after its id, {prompt_id}{PROMPT_SUFFIX}.")
    version = meta["version"]
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise PromptError(f"{name}'s version must be a whole number of 1 or more.")
    description = meta["description"]
    if not isinstance(description, str) or not description.strip():
        raise PromptError(f"{name} needs a description.")
    try:
        meta["tier"] = Tier(meta["tier"])
        meta["purpose"] = Purpose(meta["purpose"])
    except ValueError as exc:
        raise PromptError(f"{name} names an unknown tier or purpose.") from exc
    return meta


def _variable_names(value: object, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise PromptError(f"{name}'s variables must be a list of names.")
    if len(set(value)) != len(value) or not all(VARIABLE_NAME.match(item) for item in value):
        raise PromptError(f"{name}'s variables must be distinct names such as source_text.")
    return tuple(value)


def _blocks(lines: list[str], name: str) -> tuple[tuple[MessageRole, str], ...]:
    blocks: list[tuple[MessageRole, list[str]]] = []
    for line in lines:
        role = BLOCK_MARKERS.get(line)
        if role is not None:
            blocks.append((role, []))
        elif blocks:
            blocks[-1][1].append(line)
        elif line.strip():
            raise PromptError(f"{name} has text before its first [system], [user] or [assistant].")
    if not blocks:
        raise PromptError(f"{name} has no message block.")
    finished = tuple((role, "\n".join(body).strip("\n")) for role, body in blocks)
    if any(not text.strip() for _, text in finished):
        raise PromptError(f"{name} has an empty message block.")
    return finished


def _check_placeholders(
    blocks: tuple[tuple[MessageRole, str], ...], variables: tuple[str, ...], name: str
) -> None:
    placed = {match.group(1) for _, text in blocks for match in PLACEHOLDER.finditer(text)}
    unknown = sorted(placed - set(variables))
    if unknown:
        raise PromptError(f"{name} places undeclared variables: {', '.join(unknown)}.")
    unused = [variable for variable in variables if variable not in placed]
    if unused:
        raise PromptError(f"{name} declares variables it never places: {', '.join(unused)}.")


def _check_variables(template: PromptTemplate, values: Mapping[str, str]) -> None:
    missing = [variable for variable in template.variables if variable not in values]
    if missing:
        raise PromptError(f"The prompt {template.id} needs the variables {', '.join(missing)}.")
    unknown = sorted(set(values) - set(template.variables))
    if unknown:
        raise PromptError(f"The prompt {template.id} has no variables {', '.join(unknown)}.")


def _place(text: str, values: Mapping[str, str]) -> str:
    # One pass over the template: a value is never searched for placeholders itself.
    return PLACEHOLDER.sub(lambda match: values[match.group(1)], text)
