"""The knowledge specialist: one policy search, no model call.

It calls `search_policies` with the task's instruction (the question as it stands alone) and keeps
the top 3 passages with their ids, their text marked as data, for the answer to cite.
"""

from typing import Any, Final

from verve.ai.copilot.nodes.common import run_tool, task_context
from verve.ai.copilot.runtime.base import RunHandle, StepRecord
from verve.ai.copilot.state import (
    CopilotState,
    Finding,
    FindingStatus,
    PassageRef,
    StateUpdate,
    Task,
)
from verve.ai.guardrails.datamark import DataKind, mark_untrusted

SEARCH_TOOL: Final = "search_policies"
MAX_PASSAGES: Final = 3
DATA_OPEN: Final = "<data"


async def knowledge(
    state: CopilotState, task: Task, run: RunHandle, step: StepRecord
) -> StateUpdate:
    """Search the policies for the task; the passages are the finding."""
    del state  # the task holds the question
    step.outcome = "search"
    ctx = task_context(run, task.id)
    result = await run_tool(
        run, ctx, f"{task.id}.1.call_1", SEARCH_TOOL, {"query": task.instruction}
    )
    passages = [passage(line) for line in result.data.get("passages", [])[:MAX_PASSAGES]]
    finding = Finding(
        task_id=task.id,
        specialist=task.specialist,
        tool_results=[result],
        passages=passages,
        status=FindingStatus.DONE if result.ok else FindingStatus.ERROR,
    )
    return {"findings": [finding]}


def passage(line: dict[str, Any]) -> PassageRef:
    """Return one passage of the search's data, its text marked as data if it is not yet."""
    text = str(line["text"])
    if not text.startswith(DATA_OPEN):
        text = mark_untrusted(text, DataKind.PASSAGE)
    return PassageRef(
        chunk_id=line["chunk_id"],
        version_id=line["version_id"],
        document_id=line["document_id"],
        title=str(line["title"]),
        header=str(line["header"]),
        text=text,
    )
