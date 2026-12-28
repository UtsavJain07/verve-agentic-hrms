"""The fake provider's chat model, `fake/extractive-v1`: answers quoted from the sources.

A request whose prompt id starts with `copilot.` (the assistant's graph) is answered by the
agent behaviours of `fake_agent`; one whose prompt id starts with `recruiting.` or `guard.` by
`fake_recruiting`; one whose prompt id starts with `analytics.` by `fake_sql`; one whose prompt
id starts with `safety.` by `fake_guardrails`; one whose prompt id starts with `eval.` (the
evaluations' judge) by `fake_judge`. For an `answer`,
it reads the numbered `<source id="n">` blocks of the request (in its messages and its prompt's
variables), scores each source by the share of the question's content words it holds, and
answers with the best-matching sentence of each of the two best sources that reach 0.2, each
citing its `[n]`; when none does, it answers `NOT_COVERED`. For a `rewrite`, it gives the
question back unchanged. Any other purpose needs a script, a list of answers or a function of
the request, or the call raises `FakeScriptMissing`; a script also replaces the built-in answer
of its purpose, the other modules' behaviours included. A scripted answer is a text, or a
`ScriptReply` that also asks for tool calls. Usage is 1.3 tokens a word, rounded up; a stream
gives the answer word by word. Nothing depends on a clock or on chance.
"""

import re
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from verve.ai.llm.errors import FakeScriptMissing
from verve.ai.llm.providers import (
    fake_agent,
    fake_guardrails,
    fake_judge,
    fake_recruiting,
    fake_sql,
)
from verve.ai.llm.providers.base import ProviderCall, ProviderDelta, ProviderReply
from verve.ai.llm.providers.fake_vectors import stems
from verve.ai.llm.types import LLMRequest, MessageRole, Purpose, ToolCall, Usage

NOT_COVERED: Final = "NOT_COVERED"
SOURCE_BLOCK: Final = re.compile(r'<source\s+id="(\d+)"[^>]*>(.*?)</source>', re.DOTALL)
# A sentence ends at `.`, `?` or `!` before a space, or at a line break.
SENTENCE_BREAK: Final = re.compile(r"(?<=[.!?])\s+|\n+")
SENTENCE_MARKS: Final = ".!?"
STREAM_PIECE: Final = re.compile(r"\S+\s*")
MIN_SOURCE_SHARE: Final = 0.2
SOURCES_QUOTED: Final = 2
# 1.3 tokens a word, rounded up, in whole numbers: tenths of a token per word.
TENTHS_PER_WORD: Final = 13
QUESTION_VARIABLE: Final = "question"
FINISHED: Final = "stop"


@dataclass(frozen=True, slots=True)
class ScriptReply:
    """A scripted answer that may ask for tool calls.

    Attributes:
        text: The answer's text.
        tool_calls: The tool calls it asks for.
        bad_tool_calls: Tool calls that could not be used, as a provider reports them (`name:
            the arguments are not JSON`, or a message on arguments that do not match the tool's
            parameters); the gateway asks for one repair.
    """

    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    bad_tool_calls: tuple[str, ...] = ()


type ScriptAnswer = str | ScriptReply
"""One scripted answer: a text, or a reply with tool calls."""

# A script answers a purpose: with each answer of a list in turn (the last one again once they
# run out), or with a function of the request.
type Script = Sequence[ScriptAnswer] | Callable[[LLMRequest], ScriptAnswer]


class FakeChat:
    """Answers chat calls from the request alone: extracts for `answer`, echoes for `rewrite`.

    Args:
        scripts: Answers for purposes the fake has none for, or to replace its own.
    """

    name: str = "fake"

    def __init__(self, scripts: Mapping[Purpose, Script] | None = None) -> None:
        self._scripts = dict(scripts or {})
        self._turns: dict[Purpose, int] = {}

    async def chat(self, call: ProviderCall) -> ProviderReply:  # noqa: PLR0911 - a return per fake
        """Return the whole answer to one call."""
        script = self._scripts.get(call.request.purpose)
        if script is not None:
            return _scripted_reply(call, self._scripted(call.request, script))
        if fake_agent.answers(call):
            return fake_agent.reply(call)
        if fake_recruiting.answers(call):
            return fake_recruiting.reply(call)
        if fake_sql.answers(call):
            return fake_sql.reply(call)
        if fake_guardrails.answers(call):
            return fake_guardrails.reply(call)
        if fake_judge.answers(call):
            return fake_judge.reply(call)
        text = self._answer(call)
        return ProviderReply(
            text=text, finish_reason=FINISHED, usage=_usage(call, text), model=call.model.id
        )

    async def stream(self, call: ProviderCall) -> AsyncIterator[ProviderDelta | ProviderReply]:
        """Yield the answer word by word, then the whole reply."""
        reply = await self.chat(call)
        for piece in STREAM_PIECE.findall(reply.text):
            yield ProviderDelta(text=piece)
        yield reply

    def _answer(self, call: ProviderCall) -> str:
        request = call.request
        if request.purpose is Purpose.ANSWER:
            return extractive_answer(question_of(call), sources_of(call))
        if request.purpose is Purpose.REWRITE:
            return question_of(call)
        raise FakeScriptMissing(request.purpose)

    def _scripted(self, request: LLMRequest, script: Script) -> ScriptAnswer:
        if callable(script):
            return script(request)
        # A single string is one answer, not a list of its characters.
        answers: Sequence[ScriptAnswer] = [script] if isinstance(script, str) else script
        if not answers:
            raise FakeScriptMissing(request.purpose)
        turn = self._turns.get(request.purpose, 0)
        self._turns[request.purpose] = turn + 1
        return answers[min(turn, len(answers) - 1)]


def question_of(call: ProviderCall) -> str:
    """Return the question: the prompt's `question` variable, else the last user message."""
    variables = call.request.prompt.variables
    if QUESTION_VARIABLE in variables:
        return variables[QUESTION_VARIABLE].strip()
    for message in reversed(call.messages):
        if message.role is MessageRole.USER:
            return SOURCE_BLOCK.sub(" ", message.content).strip()
    return ""


def sources_of(call: ProviderCall) -> list[tuple[int, str]]:
    """Return the numbered sources in the messages and variables, by number, the first of each."""
    texts = [message.content for message in call.messages]
    texts += call.request.prompt.variables.values()
    sources: dict[int, str] = {}
    for text in texts:
        for number, body in SOURCE_BLOCK.findall(text):
            sources.setdefault(int(number), body.strip())
    return sorted(sources.items())


def extractive_answer(question: str, sources: Sequence[tuple[int, str]]) -> str:
    """Answer with the best-matching sentence of each of the two best sources, cited.

    Args:
        question: The question.
        sources: The numbered sources.

    Returns:
        One or two cited sentences, or `NOT_COVERED` when no source holds a fifth of the
        question's content words.
    """
    wanted = stems(question)
    if not wanted:
        return NOT_COVERED
    ranked = sorted(sources, key=lambda source: (-_share(wanted, source[1]), source[0]))
    quoted = [
        (number, text)
        for number, text in ranked[:SOURCES_QUOTED]
        if _share(wanted, text) >= MIN_SOURCE_SHARE
    ]
    if not quoted:
        return NOT_COVERED
    return " ".join(cited(_best_sentence(wanted, text), number) for number, text in quoted)


def cited(sentence: str, number: int) -> str:
    """Return the sentence with its citation before the closing mark, such as `... away [1].`."""
    body = sentence.strip()
    mark = body[-1] if body and body[-1] in SENTENCE_MARKS else "."
    return f"{body.rstrip(SENTENCE_MARKS).rstrip()} [{number}]{mark}"


def _best_sentence(wanted: set[str], text: str) -> str:
    """Return the sentence of `text` holding the most of the wanted words (the first of equals)."""
    sentences = [part.strip() for part in SENTENCE_BREAK.split(text) if part.strip()]
    return max(sentences, key=lambda sentence: _share(wanted, sentence))


def _share(wanted: set[str], text: str) -> float:
    """Return the share of the wanted stems that `text` holds."""
    return len(wanted & stems(text)) / len(wanted)


def _scripted_reply(call: ProviderCall, answer: ScriptAnswer) -> ProviderReply:
    """Return a scripted answer as the provider's reply."""
    reply = answer if isinstance(answer, ScriptReply) else ScriptReply(text=answer)
    spoken = " ".join([reply.text, *(f"{tool.name} {tool.args}" for tool in reply.tool_calls)])
    return ProviderReply(
        text=reply.text,
        finish_reason="tool_calls" if reply.tool_calls else FINISHED,
        usage=_usage(call, spoken),
        model=call.model.id,
        tool_calls=reply.tool_calls,
        bad_tool_calls=reply.bad_tool_calls,
    )


def _usage(call: ProviderCall, answer: str) -> Usage:
    """Count 1.3 tokens a word of the messages sent and of the answer, rounded up.

    The prompt's variables are counted where the rendered prompt placed them, in the messages.
    """
    sent = " ".join(message.content for message in call.messages)
    return Usage(input_tokens=_tokens(sent), output_tokens=_tokens(answer))


def _tokens(text: str) -> int:
    """Return 1.3 tokens a word, rounded up."""
    return (len(text.split()) * TENTHS_PER_WORD + 9) // 10
