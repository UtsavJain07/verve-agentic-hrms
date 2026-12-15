"""The graph's outline: the fixture the web app's drawing is checked against, and its shape.

When the graph changes, write the fixture again with
`uv run python -c "from pathlib import Path; from verve.ai.copilot.graph import write_outline;
write_outline(Path('backend/tests/fixtures/copilot_graph.json'))"`.
"""

import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Final

from verve.ai.copilot.graph import GRAPH, outline
from verve.ai.copilot.runtime.base import END
from verve.ai.copilot.state import NodeName

FIXTURE: Final = Path(__file__).resolve().parents[1] / "fixtures" / "copilot_graph.json"


def successors(drawn: dict[str, Any]) -> dict[str, set[str]]:
    following: dict[str, set[str]] = defaultdict(set)
    for edge in drawn["edges"]:
        following[edge["source"]].add(edge["target"])
    return following


def reachable(start: str, following: dict[str, set[str]]) -> set[str]:
    seen, waiting = {start}, [start]
    while waiting:
        for target in following[waiting.pop()] - seen:
            seen.add(target)
            waiting.append(target)
    return seen


def test_the_fixture_is_the_graphs_outline() -> None:
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == outline()


def test_every_step_of_the_assistant_is_a_node() -> None:
    drawn = outline()

    assert set(drawn["nodes"]) == {name.value for name in NodeName}
    assert drawn["entry"] == GRAPH.entry == NodeName.LOAD_CONTEXT
    assert drawn["end"] == END
    assert drawn["task_nodes"] == [NodeName.SPECIALIST, NodeName.KNOWLEDGE]


def test_every_node_is_reached_and_every_node_reaches_the_end() -> None:
    drawn = outline()
    following = successors(drawn)

    assert reachable(drawn["entry"], following) == {*drawn["nodes"], END}
    for node in drawn["nodes"]:
        assert END in reachable(node, following), node


def test_only_the_approval_gate_leads_to_execution() -> None:
    drawn = outline()

    into_execute = [edge for edge in drawn["edges"] if edge["target"] == NodeName.EXECUTE]

    assert into_execute == [
        {"source": NodeName.APPROVAL_GATE, "target": NodeName.EXECUTE, "conditional": True}
    ]
    assert GRAPH.edges_into(NodeName.EXECUTE) == {NodeName.APPROVAL_GATE}
