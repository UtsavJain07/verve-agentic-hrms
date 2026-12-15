"""Degraded mode: no model could route the question, so the run answers without one.

The message is classified by keywords (`degraded.classify`). A knowledge question still gets the
top 3 passages of a policy search, as citations, with one template sentence; any other question
gets "Vera is paused right now." and the page where the asker can do it themselves. The `degraded`
event carries the reason and the links; the run ends `degraded`, with no exception.
"""

from typing import Final

from verve.ai.copilot import degraded as rules
from verve.ai.copilot.nodes.common import release_sentences, run_tool
from verve.ai.copilot.nodes.knowledge import MAX_PASSAGES, SEARCH_TOOL, passage
from verve.ai.copilot.nodes.synthesize import citation
from verve.ai.copilot.runtime.base import RunHandle, StepRecord
from verve.ai.copilot.schemas import RunEventType
from verve.ai.copilot.state import (
    CopilotState,
    DegradedReason,
    Notice,
    NoticeKind,
    RunOutcome,
    SourceKind,
    SourceRef,
    StateUpdate,
)

PAUSED_NOTICE: Final = "Vera is paused right now, so this answer comes without the model."
CALL_ID: Final = "degraded.1.call_1"


async def degraded(state: CopilotState, run: RunHandle, step: StepRecord) -> StateUpdate:
    """Answer from a policy search or a link, with no model."""
    area = rules.classify(state.message)
    step.outcome = area.value
    reason = state.degraded or DegradedReason.PROVIDER_UNAVAILABLE
    sources = await _passages(state, run) if area is rules.Area.KNOWLEDGE else []
    link = rules.AREA_LINKS[area]
    await run.emit(
        RunEventType.DEGRADED,
        {"reason": reason, "links": [{"label": link.label, "href": link.href}]},
    )
    for source in sources:
        await run.emit(RunEventType.CITATION, citation(source, state.message))
    if sources:
        text = rules.PASSAGES_SENTENCE
        cited = [source.n for source in sources]
    else:
        text, cited = rules.paused_sentence(area), []
    released = await release_sentences(run, state, [text], citations=cited)
    return {
        "sources": sources,
        "answer": [*state.answer, *released],
        "notices": [*state.notices, Notice(kind=NoticeKind.DEGRADED, text=PAUSED_NOTICE)],
        "outcome": RunOutcome.DEGRADED,
    }


async def _passages(state: CopilotState, run: RunHandle) -> list[SourceRef]:
    result = await run_tool(run, run.tools, CALL_ID, SEARCH_TOOL, {"query": state.message})
    found = [passage(line) for line in result.data.get("passages", [])[:MAX_PASSAGES]]
    return [
        SourceRef(
            n=number,
            kind=SourceKind.PASSAGE,
            title=item.title,
            text=item.text,
            document_id=item.document_id,
            version_id=item.version_id,
            chunk_id=item.chunk_id,
        )
        for number, item in enumerate(found, start=1)
    ]
