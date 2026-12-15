"""The assistant's graph: its nodes, its edges, and the runtime that runs it.

```
load_context → guard_in → {refuse_safely | route}
route → {respond_direct | specialist (one task) | knowledge (one task) | plan | degraded}
plan → one branch per task: specialist | knowledge          (at most 3, at once)
specialist | knowledge → synthesize                         (after every task)
respond_direct | synthesize → verify → {end | stage_proposals}
stage_proposals → {approval_gate | end (a replay)}
approval_gate → {execute | confirm};  execute → confirm → end
refuse_safely → end;  degraded → end
```

Only `approval_gate` leads to `execute`. `outline()` is the graph as plain data; the web app's
drawing of the graph is checked against it through `backend/tests/fixtures/copilot_graph.json`.
"""

import json
from pathlib import Path
from typing import Any, Final

from verve.ai.copilot.nodes.approval_gate import after_approval_gate, approval_gate
from verve.ai.copilot.nodes.confirm import confirm
from verve.ai.copilot.nodes.degraded import degraded
from verve.ai.copilot.nodes.execute import execute
from verve.ai.copilot.nodes.guard_in import after_guard_in, guard_in
from verve.ai.copilot.nodes.knowledge import knowledge
from verve.ai.copilot.nodes.load_context import load_context
from verve.ai.copilot.nodes.plan import after_plan, plan
from verve.ai.copilot.nodes.refuse_safely import refuse_safely
from verve.ai.copilot.nodes.respond_direct import respond_direct
from verve.ai.copilot.nodes.route import after_route, route
from verve.ai.copilot.nodes.specialist import specialist
from verve.ai.copilot.nodes.stage_proposals import after_stage_proposals, stage_proposals
from verve.ai.copilot.nodes.synthesize import synthesize
from verve.ai.copilot.nodes.verify import after_verify, verify
from verve.ai.copilot.runtime.base import END, Branch, Edge, GraphRuntime, GraphSpec
from verve.ai.copilot.runtime.langgraph import LangGraphRuntime
from verve.ai.copilot.runtime.store import CheckpointStore
from verve.ai.copilot.state import NodeName

GRAPH: Final = GraphSpec(
    entry=NodeName.LOAD_CONTEXT,
    nodes={
        NodeName.LOAD_CONTEXT: load_context,
        NodeName.GUARD_IN: guard_in,
        NodeName.ROUTE: route,
        NodeName.RESPOND_DIRECT: respond_direct,
        NodeName.PLAN: plan,
        NodeName.SYNTHESIZE: synthesize,
        NodeName.VERIFY: verify,
        NodeName.STAGE_PROPOSALS: stage_proposals,
        NodeName.APPROVAL_GATE: approval_gate,
        NodeName.EXECUTE: execute,
        NodeName.CONFIRM: confirm,
        NodeName.DEGRADED: degraded,
        NodeName.REFUSE_SAFELY: refuse_safely,
    },
    task_nodes={NodeName.SPECIALIST: specialist, NodeName.KNOWLEDGE: knowledge},
    edges=(
        Edge(NodeName.LOAD_CONTEXT, NodeName.GUARD_IN),
        Edge(NodeName.SPECIALIST, NodeName.SYNTHESIZE),
        Edge(NodeName.KNOWLEDGE, NodeName.SYNTHESIZE),
        Edge(NodeName.RESPOND_DIRECT, NodeName.VERIFY),
        Edge(NodeName.SYNTHESIZE, NodeName.VERIFY),
        Edge(NodeName.EXECUTE, NodeName.CONFIRM),
        Edge(NodeName.CONFIRM, END),
        Edge(NodeName.REFUSE_SAFELY, END),
        Edge(NodeName.DEGRADED, END),
    ),
    branches={
        NodeName.GUARD_IN: Branch(after_guard_in, (NodeName.REFUSE_SAFELY, NodeName.ROUTE)),
        NodeName.ROUTE: Branch(
            after_route,
            (
                NodeName.RESPOND_DIRECT,
                NodeName.SPECIALIST,
                NodeName.KNOWLEDGE,
                NodeName.PLAN,
                NodeName.DEGRADED,
            ),
        ),
        NodeName.PLAN: Branch(
            after_plan, (NodeName.SPECIALIST, NodeName.KNOWLEDGE, NodeName.SYNTHESIZE)
        ),
        NodeName.VERIFY: Branch(after_verify, (NodeName.STAGE_PROPOSALS, END)),
        NodeName.STAGE_PROPOSALS: Branch(after_stage_proposals, (NodeName.APPROVAL_GATE, END)),
        NodeName.APPROVAL_GATE: Branch(after_approval_gate, (NodeName.EXECUTE, NodeName.CONFIRM)),
    },
)


def build_runtime(store: CheckpointStore, *, frozen: bool) -> GraphRuntime:
    """Return the runtime that runs `GRAPH`, checkpointing through `store`.

    Args:
        store: Where checkpoints are kept.
        frozen: Whether the clock is frozen (fan-out tasks then run one at a time).
    """
    return LangGraphRuntime(GRAPH, store, frozen=frozen)


def outline() -> dict[str, Any]:
    """Return the graph as plain data: its nodes in order, its fan-out nodes and its edges.

    Each edge is `{"source", "target", "conditional"}`; `end` is where a run finishes.
    """
    nodes = [*GRAPH.nodes, *GRAPH.task_nodes]
    order = {name: index for index, name in enumerate(NodeName)}
    edges = [
        {"source": edge.source.value, "target": str(edge.target), "conditional": False}
        for edge in GRAPH.edges
    ]
    edges += [
        {"source": source.value, "target": str(target), "conditional": True}
        for source, branch in GRAPH.branches.items()
        for target in branch.targets
    ]
    return {
        "entry": GRAPH.entry.value,
        "end": END,
        "nodes": [name.value for name in sorted(nodes, key=order.__getitem__)],
        "task_nodes": [name.value for name in GRAPH.task_nodes],
        "edges": sorted(edges, key=lambda e: (order[NodeName(e["source"])], e["target"])),
    }


def write_outline(path: Path) -> None:
    """Write `outline()` as the JSON the web app's graph test reads."""
    path.write_text(json.dumps(outline(), indent=2) + "\n", encoding="utf-8")
