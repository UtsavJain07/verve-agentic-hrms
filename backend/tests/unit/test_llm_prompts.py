"""Prompt files: the package's all render, and the format's rules hold."""

import hashlib
import re
from typing import Final

import pytest

from testkit.ai import prompt, prompts_with
from verve.ai.llm.errors import PromptError
from verve.ai.llm.prompts import PROMPTS_DIR, PromptRegistry, parse_prompt
from verve.ai.llm.types import MessageRole, PromptRef, Purpose, Tier

FILE: Final = b"""---
id: test.answer
version: 2
tier: strong
purpose: answer
variables: [question, sources]
description: Answers from the sources.
---

[system]
Answer only from the sources.

[user]
Question: {{question}}

Sources:
{{sources}}
"""
PACKAGE: Final = PromptRegistry.load()


@pytest.mark.parametrize("prompt_id", PACKAGE.ids() or ["none"])
def test_every_package_prompt_renders_with_example_variables(prompt_id: str) -> None:
    if prompt_id == "none":
        assert not list(PROMPTS_DIR.glob("*.md"))
        return
    template = PACKAGE.template(prompt_id)
    values = {name: f"<{name} example>" for name in template.variables}

    rendered = PACKAGE.render(PromptRef(id=prompt_id, version=template.version, variables=values))

    assert rendered.messages
    assert all(f"<{name} example>" in str(rendered.messages) for name in template.variables)
    assert not re.search(r"\{\{|\}\}", "".join(message.content for message in rendered.messages))
    path = PROMPTS_DIR / f"{prompt_id}.md"
    assert rendered.prompt_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_prompt_file_is_front_matter_then_message_blocks() -> None:
    template = parse_prompt(FILE, "test.answer.md")

    assert (template.id, template.version, template.tier, template.purpose) == (
        "test.answer",
        2,
        Tier.STRONG,
        Purpose.ANSWER,
    )
    assert template.variables == ("question", "sources")
    assert template.blocks == (
        (MessageRole.SYSTEM, "Answer only from the sources."),
        (MessageRole.USER, "Question: {{question}}\n\nSources:\n{{sources}}"),
    )
    assert template.sha256 == hashlib.sha256(FILE).hexdigest()


def test_rendering_places_values_once_without_expanding_them() -> None:
    registry = PromptRegistry([parse_prompt(FILE, "test.answer.md")])

    rendered = registry.render(
        PromptRef(
            id="test.answer",
            version=2,
            variables={"question": "What is {{sources}}?", "sources": "[1] Twelve days."},
        )
    )

    assert rendered.messages[1].content == (
        "Question: What is {{sources}}?\n\nSources:\n[1] Twelve days."
    )


@pytest.mark.parametrize(
    ("ref", "message"),
    [
        (PromptRef(id="test.other", version=2), "no prompt test.other"),
        (PromptRef(id="test.answer", version=1), "at version 2, not 1"),
        (PromptRef(id="test.answer", version=2, variables={"question": "q"}), "sources"),
        (
            PromptRef(
                id="test.answer",
                version=2,
                variables={"question": "q", "sources": "s", "extra": "x"},
            ),
            "extra",
        ),
    ],
)
def test_a_reference_that_does_not_match_the_file_raises(ref: PromptRef, message: str) -> None:
    registry = PromptRegistry([parse_prompt(FILE, "test.answer.md")])

    with pytest.raises(PromptError, match=message):
        registry.render(ref)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"\xff\xfe", "not UTF-8"),
        (b"id: test.answer\n", "front matter"),
        (FILE.replace(b"id: test.answer", b"id: test.other"), "test.other"),
        (FILE.replace(b"version: 2", b"version: 0"), "version"),
        (FILE.replace(b"tier: strong", b"tier: huge"), "tier"),
        (FILE.replace(b"purpose: answer", b"purpose: chat"), "purpose"),
        (FILE.replace(b"description: Answers from the sources.\n", b""), "description"),
        (FILE.replace(b"[question, sources]", b"[question, question, sources]"), "distinct"),
        (FILE.replace(b"[question, sources]", b"[Question, sources]"), "distinct"),
        (FILE.replace(b"{{sources}}", b"{{source}}"), "source"),
        (FILE.replace(b"Sources:\n{{sources}}", b"Sources:"), "sources"),
        (FILE.replace(b"[system]", b"[narrator]"), "text before"),
        (FILE.replace(b"Answer only from the sources.", b""), "empty message block"),
    ],
)
def test_a_file_that_breaks_a_rule_raises_and_names_the_file(content: bytes, message: str) -> None:
    with pytest.raises(PromptError, match=message) as refused:
        parse_prompt(content, "test.answer.md")

    assert "test.answer.md" in str(refused.value)


def test_two_prompts_with_one_id_are_refused_and_a_missing_folder_holds_none() -> None:
    template = parse_prompt(FILE, "test.answer.md")

    with pytest.raises(PromptError, match="Two prompts"):
        PromptRegistry([template, template])
    assert PromptRegistry.load(PROMPTS_DIR / "missing").ids() == []


def test_the_test_kit_writes_prompts_and_adds_them_to_the_package_s() -> None:
    added = prompt("test.kit", variables=("question",))
    registry = prompts_with(added)

    rendered = registry.render(
        PromptRef(id="test.kit", version=1, variables={"question": "Sick leave?"})
    )

    assert set(PACKAGE.ids()) | {"test.kit"} == set(registry.ids())
    assert [message.content for message in rendered.messages] == [
        "You answer briefly.",
        "Sick leave?",
    ]
