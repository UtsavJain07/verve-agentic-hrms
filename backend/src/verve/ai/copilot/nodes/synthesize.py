"""Writing the answer: numbered sources from the findings, then a streamed, gated answer.

The sources are numbered in task order: each task's tool results that gave data (or named
several candidates), its passages, then its proposals' summaries. Each becomes a `citation` event
before the answer starts. The strong tier writes the answer from them; every sentence passes the
answer gate before it is released (§ gate). When the run has no budget or time left, the answer
is a template instead: one sentence per source, quoted from it, and the partial notice.
"""

import re
from collections.abc import Sequence
from typing import Any, Final, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.ai.copilot.budgets import PARTIAL_NOTICE
from verve.ai.copilot.degraded import page_name
from verve.ai.copilot.gate import AnswerGate, GateResult, RunChecker
from verve.ai.copilot.nodes.common import call_context, model_request
from verve.ai.copilot.prompting import PROPOSAL_TITLE, synthesize_prompt
from verve.ai.copilot.runtime.base import RunHandle, StepRecord
from verve.ai.copilot.schemas import RunEventType
from verve.ai.copilot.state import (
    CopilotState,
    Finding,
    NodeName,
    Notice,
    NoticeKind,
    ReleasedSentence,
    RunOutcome,
    SourceKind,
    SourceRef,
    StateUpdate,
)
from verve.ai.guardrails.provenance import NumberPool
from verve.ai.guardrails.scope import DirectoryEntry, DirectoryIndex, VisibleSet
from verve.ai.llm.errors import BudgetExceeded
from verve.ai.llm.types import LLMRequest, Purpose, Tier
from verve.ai.rag.abstain import current_thresholds
from verve.ai.rag.words import clip, stems
from verve.ai.text.sentences import split_sentences
from verve.ai.tools.base import ProposedAction, ToolErrorKind, ToolResult
from verve.core.context import system_context
from verve.core.db import transaction
from verve.modules.org.models import Employee

SEARCH_TOOL: Final = "search_policies"
QUOTE_MAX: Final = 280
NOTES: Final = ("ask:", "cannot:")
DATA_TAG: Final = re.compile(r"</?data[^>]*>")
READ_REASON: Final = "copilot-directory"
# A tool's name, read as a title: "get_leave_balances" is "Leave balances".
TITLE_PREFIXES: Final = ("get_", "list_my_", "list_", "find_", "explain_")


async def synthesize(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
    """Number the sources, then write the answer through the gate, or the partial template."""
    sources = numbered_sources(state.findings)
    question = state.route.standalone_question if state.route is not None else state.message
    for source in sources:
        await run.emit(
            RunEventType.CITATION, citation(source, question), sensitive=source.sensitive
        )
    proposals = [proposal for finding in state.findings for proposal in finding.proposals]
    stopped = any(finding.stopped for finding in state.findings)
    update: StateUpdate = {"sources": sources, "proposals": proposals}
    result: GateResult | None = None
    if not (run.budget.exhausted or run.active.expired):
        checker = await run_checker(state, run, sources)
        try:
            result = await _write(state, run, step, checker, sources)
        except BudgetExceeded:
            result = None
    if result is None:
        released = await _template(state, run, sources)
        update.update(answer=[*state.answer, *released])
        stopped = True
    else:
        update.update(
            answer=[*state.answer, *result.released],
            verdicts=[*state.verdicts, *result.verdicts],
            regenerated=result.regenerated,
        )
    notices = [*state.notices]
    if stopped:
        notices.append(Notice(kind=NoticeKind.PARTIAL, text=PARTIAL_NOTICE))
    update.update(notices=notices, outcome=RunOutcome.PARTIAL if stopped else RunOutcome.ANSWERED)
    return update


def numbered_sources(findings: Sequence[Finding]) -> list[SourceRef]:
    """Number the findings' sources in task order: tool results, passages, then proposals."""
    sources: list[SourceRef] = []
    for finding in findings:
        for result in finding.tool_results:
            text = _result_text(result)
            if text:
                sources.append(
                    SourceRef(
                        n=len(sources) + 1,
                        kind=SourceKind.TOOL,
                        title=tool_title(result.tool),
                        text=text,
                        tool=result.tool,
                        sensitive=result.sensitive,
                    )
                )
        for passage in finding.passages:
            sources.append(
                SourceRef(
                    n=len(sources) + 1,
                    kind=SourceKind.PASSAGE,
                    title=passage.title,
                    text=passage.text,
                    document_id=passage.document_id,
                    version_id=passage.version_id,
                    chunk_id=passage.chunk_id,
                )
            )
        sources.extend(
            _proposal_source(len(sources) + 1 + offset, proposal)
            for offset, proposal in enumerate(finding.proposals)
        )
    return sources


def citation(source: SourceRef, question: str = "") -> dict[str, Any]:
    """Return a source as its `citation` event's data.

    A passage's quote is its sentence closest to the question, the one the answer most likely
    draws on; a tool's fact, or a passage that shares no word with the question, shows its start.
    """
    text = " ".join(DATA_TAG.sub(" ", source.text).split())
    closest = closest_sentence(question, text) if source.kind is SourceKind.PASSAGE else ""
    quote = closest or text[:QUOTE_MAX]
    return {
        "n": source.n,
        "kind": source.kind,
        "title": source.title,
        "document_id": source.document_id,
        "version_id": source.version_id,
        "chunk_id": source.chunk_id,
        "quote": quote,
        "tool": source.tool,
    }


def closest_sentence(question: str, text: str) -> str:
    """Return the sentence of `text` that shares the most content words with `question`.

    The first of equals wins; the sentence is cut at a word to `QUOTE_MAX` characters. Empty when
    no sentence shares a word with the question.
    """
    wanted = stems(question)
    best, best_shared = "", 0
    for span in split_sentences(text):
        sentence = text[span.start : span.end]
        shared = len(wanted & stems(sentence))
        if shared > best_shared:
            best, best_shared = sentence, shared
    return clip(best, QUOTE_MAX) if best else ""


def tool_title(tool: str) -> str:
    """Return a tool's name as a source's title: `get_leave_balances` is "Leave balances"."""
    name = next((tool.removeprefix(p) for p in TITLE_PREFIXES if tool.startswith(p)), tool)
    return name.replace("_", " ").capitalize()


async def run_checker(
    state: CopilotState, run: RunHandle, sources: Sequence[SourceRef]
) -> RunChecker:
    """Return the run's checks over its sources: the numbers, the directory and the people."""
    pool = NumberPool(year=state.today.year)
    pool.add_text(state.message)
    for source in sources:
        pool.add_text(DATA_TAG.sub(" ", source.text))
    results = [result for finding in state.findings for result in finding.tool_results]
    for result in results:
        for fact in result.facts:
            pool.add(fact.numbers)
        # A result of several lines is a list the answer may repeat, and count.
        lines = [line for line in result.text.splitlines() if line.strip()]
        if len(lines) > 1:
            pool.note_list(len(lines))
    index = await load_directory(run)
    visible = VisibleSet(
        asker=state.user.employee_id,
        named=index.ids_of(code for result in results for code in result.named),
        private=index.ids_of(code for result in results for code in result.private),
    )
    return RunChecker(
        sources=sources,
        pool=pool,
        index=index,
        visible=visible,
        gateway=run.gateway,
        call=call_context(state, Purpose.GROUND),
        thresholds=current_thresholds().grounding,
    )


async def load_directory(run: RunHandle) -> DirectoryIndex:
    """Return every employee's name, code and work email, read as the system."""
    sessions = cast(async_sessionmaker[AsyncSession] | None, run.tools.sessions)
    if sessions is None:
        return DirectoryIndex()
    async with transaction(sessions, system_context(READ_REASON)) as session:
        rows = (
            await session.execute(
                select(
                    Employee.id,
                    Employee.first_name,
                    Employee.last_name,
                    Employee.code,
                    Employee.work_email,
                )
            )
        ).all()
    return DirectoryIndex(
        entries=tuple(
            DirectoryEntry(
                employee_id=row.id,
                name=f"{row.first_name} {row.last_name}",
                code=row.code,
                email=str(row.work_email),
            )
            for row in rows
        )
    )


async def _write(
    state: CopilotState,
    run: RunHandle,
    step: StepRecord,
    checker: RunChecker,
    sources: Sequence[SourceRef],
) -> GateResult:
    question = state.route.standalone_question if state.route is not None else state.message
    notes = [f.note for f in state.findings if f.note.startswith(NOTES)]

    def request_for(released: Sequence[str], feedback: str) -> LLMRequest:
        prompt = synthesize_prompt(
            state,
            question=question,
            sources=sources,
            notes=notes,
            released=released,
            feedback=feedback,
        )
        return model_request(
            state,
            run,
            node=NodeName.SYNTHESIZE,
            purpose=Purpose.SYNTHESIZE,
            tier=Tier.STRONG,
            prompt=prompt,
        )

    specialists = state.route.specialists if state.route is not None else []
    gate = AnswerGate(
        run,
        step,
        checker,
        start=len(state.answer),
        page=page_name(specialists),
        sensitive=frozenset(source.n for source in sources if source.sensitive),
        may_regenerate=not state.regenerated,
    )
    return await gate.answer(request_for)


async def _template(
    state: CopilotState, run: RunHandle, sources: Sequence[SourceRef]
) -> list[ReleasedSentence]:
    """Release one sentence per source, quoted from it, as a model would have cited it."""
    released: list[ReleasedSentence] = []
    for source in sources:
        text = _first_sentence(DATA_TAG.sub(" ", source.text))
        if not text:
            continue
        if source.title == PROPOSAL_TITLE:
            text = f"I prepared {text[:1].lower()}{text[1:]}"
        sentence = ReleasedSentence(
            index=len(state.answer) + len(released),
            text=f"{text} [{source.n}].",
            citations=[source.n],
        )
        await run.emit(
            RunEventType.ANSWER_DELTA,
            {"index": sentence.index, "text": sentence.text, "citations": sentence.citations},
            sensitive=source.sensitive,
        )
        released.append(sentence)
    return released


def _first_sentence(text: str) -> str:
    body = " ".join(text.split())
    spans = split_sentences(body)
    first = body[spans[0].start : spans[0].end] if spans else body
    return first.rstrip(".!? ").strip()


def _result_text(result: ToolResult) -> str:
    """Return what a result gives the answer: its text, or the candidates it could not choose."""
    if result.tool == SEARCH_TOOL or result.proposal is not None:
        return ""
    if result.ok:
        return result.text.strip()
    if result.error is not None and result.error.kind is ToolErrorKind.AMBIGUOUS:
        lines = [result.error.message]
        lines += [f"{c.name} ({c.code})" for c in result.error.candidates]
        return "\n".join(lines)
    return ""


def _proposal_source(n: int, proposal: ProposedAction) -> SourceRef:
    rows = [
        f"{row.label}: {row.before} to {row.after}" if row.before else f"{row.label}: {row.after}"
        for row in proposal.preview.rows
    ]
    return SourceRef(
        n=n,
        kind=SourceKind.TOOL,
        title=PROPOSAL_TITLE,
        text="\n".join([f"{proposal.summary}.", *rows]),
        tool=proposal.tool,
    )
