"""Rendering the assistant's prompts: the compact state, the sources, the calendar, tool turns.

Every prompt reads machine-readable blocks that a real model and the fake one both understand:

- the compact state (`compact_state`, at most 1,200 tokens): `<today>`, `<role>`, `<page>`,
  `<summary>` (at most 300 tokens), `<previous_question>` and `<previous_answer>` (at most 300
  tokens together) and `<question>`;
- `<calendar>`: the next 14 days at the asker's office, today first (`ai.text.dates`);
- `<sources>`: one source a line, `[n] title: first line`, its further lines indented by two
  spaces (`sources_block`);
- `<task>`, `<tools>` and `<specialist>` for a specialist; `<specialists>` for the planner;
  `<notes>`, `<released>` and `<feedback>` for the answer.

Text placed inside a tag has `&`, `<` and `>` escaped, so a message can never close a tag of its
own; a source datamarked as a whole (`<data kind="passage">...</data>`) keeps that one pair of
tags, so the model sees where the data starts and ends. A tool's result goes back to the model as
a `tool` message whose content is a JSON object (`tool_result_message`).
"""

import html
import json
import re
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any, Final

from verve.ai.copilot.state import CopilotState, NodeName, Route, SourceRef, Task
from verve.ai.llm.types import Message, MessageRole, PromptRef, ToolCall
from verve.ai.text.dates import calendar_block, day_label
from verve.ai.text.tokens import count_tokens, truncate_tokens
from verve.ai.tools.base import ToolResult

COMPACT_STATE_MAX_TOKENS: Final = 1200
SUMMARY_MAX_TOKENS: Final = 300
# The previous turn's question and answer share this many tokens.
LAST_TURN_MAX_TOKENS: Final = 300
PROMPT_IDS: Final[Mapping[NodeName, str]] = MappingProxyType(
    {
        NodeName.ROUTE: "copilot.route",
        NodeName.PLAN: "copilot.plan",
        NodeName.SPECIALIST: "copilot.specialist",
        NodeName.SYNTHESIZE: "copilot.synthesize",
        NodeName.RESPOND_DIRECT: "copilot.direct",
    }
)
# Each node's prompt version: the router's is 2 since it lists the analytics specialist.
PROMPT_VERSIONS: Final[Mapping[NodeName, int]] = MappingProxyType(
    {
        NodeName.ROUTE: 2,
        NodeName.PLAN: 1,
        NodeName.SPECIALIST: 1,
        NodeName.SYNTHESIZE: 1,
        NodeName.RESPOND_DIRECT: 1,
    }
)
# The title of a source that is an action prepared for the asker to approve.
PROPOSAL_TITLE: Final = "Proposed action"
CONTINUATION_INDENT: Final = "  "
# A datamark's opening or closing tag, as `mark_untrusted` writes it.
DATA_TAG: Final = re.compile(r'<data kind="[a-z_]+">|</data>')
OPEN_BRACKET: Final = "&lt;"


def escaped(text: str) -> str:
    """Return text as it goes inside a tag: `&`, `<` and `>` escaped."""
    return html.escape(text, quote=False)


def tagged(name: str, text: str) -> str:
    """Return `<name>text</name>`, the text escaped."""
    return f"<{name}>{escaped(text)}</{name}>"


def calendar_of(state: CopilotState) -> str:
    """Return the run's calendar block; without one, the next 14 days with no holiday."""
    return state.calendar or calendar_block(state.today, {})


def compact_state(state: CopilotState, *, question: str | None = None) -> str:
    """Return the run as the router and the planner see it, in at most 1,200 tokens.

    Args:
        state: The run.
        question: The question to show; the asker's message when omitted.

    Returns:
        The tags, one a line; the empty ones are left out.
    """
    lines = [tagged("today", day_label(state.today)), tagged("role", state.user.role.value)]
    if state.page is not None:
        lines.append(tagged("page", state.page.page))
    if state.summary:
        lines.append(tagged("summary", truncate_tokens(state.summary, SUMMARY_MAX_TOKENS)))
    if state.last_turn is not None:
        half = LAST_TURN_MAX_TOKENS // 2
        lines.append(tagged("previous_question", truncate_tokens(state.last_turn.question, half)))
        lines.append(tagged("previous_answer", truncate_tokens(state.last_turn.answer, half)))
    head = "\n".join(lines)
    room = COMPACT_STATE_MAX_TOKENS - count_tokens(head) - count_tokens(tagged("question", ""))
    asked = truncate_tokens(question if question is not None else state.message, max(room, 0))
    return f"{head}\n{tagged('question', asked)}"


def route_prompt(state: CopilotState) -> PromptRef:
    """Return the router's prompt for the run."""
    return _ref(NodeName.ROUTE, context=compact_state(state))


def plan_prompt(state: CopilotState, route: Route) -> PromptRef:
    """Return the planner's prompt: the question and the specialists the router chose."""
    return _ref(
        NodeName.PLAN,
        context=compact_state(state, question=route.standalone_question),
        specialists=", ".join(specialist.value for specialist in route.specialists),
        calendar=calendar_of(state),
    )


def specialist_prompt(state: CopilotState, task: Task, tools: Sequence[str]) -> PromptRef:
    """Return a specialist's prompt for one task, naming the tools it may call."""
    return _ref(
        NodeName.SPECIALIST,
        specialist=task.specialist.value,
        task=escaped(task.instruction),
        tools=", ".join(tools),
        calendar=calendar_of(state),
    )


def synthesize_prompt(  # noqa: PLR0913 - keyword-only, one per block of the prompt
    state: CopilotState,
    *,
    question: str,
    sources: Sequence[SourceRef],
    notes: Sequence[str] = (),
    released: Sequence[str] = (),
    feedback: str = "",
) -> PromptRef:
    """Return the answer's prompt.

    Args:
        state: The run.
        question: The question, as it reads on its own.
        sources: The numbered sources.
        notes: What specialists said that is not a source, such as `cannot: team_calendar`.
        released: Sentences already shown, when the answer is written again.
        feedback: What was wrong with the withheld sentence, when the answer is written again.
    """
    return _ref(
        NodeName.SYNTHESIZE,
        question=escaped(question),
        calendar=calendar_of(state),
        sources=sources_block(sources),
        notes="\n".join(escaped(note) for note in notes),
        released="\n".join(escaped(sentence) for sentence in released),
        feedback=escaped(feedback),
    )


def direct_prompt(state: CopilotState, intent: str) -> PromptRef:
    """Return the prompt of a direct answer, for the router's intent."""
    return _ref(NodeName.RESPOND_DIRECT, context=compact_state(state), intent=escaped(intent))


def sources_block(sources: Sequence[SourceRef]) -> str:
    """Return the numbered sources: `[n] title: first line`, further lines indented."""
    return "\n".join(source_lines(source) for source in sources)


def source_lines(source: SourceRef) -> str:
    """Return one source as the prompt shows it."""
    title = " ".join(source.title.replace(":", " -").split())
    first, *rest = marked_text(source.text).splitlines() or [""]
    lines = [f"[{source.n}] {escaped(title)}: {first.strip()}"]
    lines += [CONTINUATION_INDENT + line.strip() for line in rest if line.strip()]
    return "\n".join(lines)


def marked_text(text: str) -> str:
    """Return a source's text with its datamarks kept as tags and any other tag made text.

    `mark_untrusted` has already defused a `<data` written inside untrusted text, so every data
    tag left is a real wrapper, and is kept as is. Any other `<` is written as `&lt;`, so the text
    cannot close one of the prompt's own blocks.
    """
    pieces: list[str] = []
    done = 0
    for found in DATA_TAG.finditer(text):
        pieces += [text[done : found.start()].replace("<", OPEN_BRACKET), found.group()]
        done = found.end()
    pieces.append(text[done:].replace("<", OPEN_BRACKET))
    return "".join(pieces).strip()


def tool_calls_message(text: str, calls: Sequence[ToolCall]) -> Message:
    """Return the model's turn that asked for tool calls, as it goes back in the next round."""
    return Message(role=MessageRole.ASSISTANT, content=text, tool_calls=list(calls))


def tool_result_message(call_id: str, result: ToolResult) -> Message:
    """Return a tool's result as the `tool` message the model reads: a JSON object.

    A result with data gives `{"tool", "ok": true, "text"}`; a failure gives `{"tool", "ok":
    false, "error", "message"}` and, for an ambiguous reference, its `candidates`.
    """
    content: dict[str, Any] = {"tool": result.tool, "ok": result.ok}
    if result.ok:
        content["text"] = result.proposal.summary if result.proposal else result.text
    elif result.error is not None:
        content["error"] = result.error.kind.value
        content["message"] = result.error.message
        if result.error.candidates:
            content["candidates"] = [
                candidate.model_dump(mode="json", exclude_none=True)
                for candidate in result.error.candidates
            ]
    return Message(
        role=MessageRole.TOOL,
        content=json.dumps(content, ensure_ascii=False, sort_keys=True),
        tool_call_id=call_id,
    )


def _ref(node: NodeName, **variables: str) -> PromptRef:
    return PromptRef(id=PROMPT_IDS[node], version=PROMPT_VERSIONS[node], variables=variables)
