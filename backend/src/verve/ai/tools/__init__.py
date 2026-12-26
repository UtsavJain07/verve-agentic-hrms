"""The assistant's tools: each wraps one existing service and runs as the asker.

Importing the package registers every tool in `REGISTRY`. A specialist binds the asker's tools
(`REGISTRY.bind`), describes them to the model (`REGISTRY.specs`) and runs each call through
`call_tool`; write tools only propose (`ProposedAction`), and `execute.execute_action` carries
out an approved proposal exactly once.
"""

from verve.ai.tools import (
    analytics,
    approvals,
    knowledge,
    leave,
    payroll,
    people,
    recruiting,
    time,
    work,
)
from verve.ai.tools.base import (
    ActionPreview,
    ActionResult,
    Effect,
    Fact,
    PreviewRow,
    ProposedAction,
    Provenance,
    Risk,
    SandboxResults,
    Scope,
    Specialist,
    Tool,
    ToolCandidate,
    ToolContext,
    ToolError,
    ToolErrorKind,
    ToolFailure,
    ToolResult,
)
from verve.ai.tools.registry import REGISTRY, ToolRegistry, call_tool, tool

# The tool modules are imported for what they register.
TOOL_MODULES = (analytics, approvals, knowledge, leave, payroll, people, recruiting, time, work)

__all__ = [
    "REGISTRY",
    "TOOL_MODULES",
    "ActionPreview",
    "ActionResult",
    "Effect",
    "Fact",
    "PreviewRow",
    "ProposedAction",
    "Provenance",
    "Risk",
    "SandboxResults",
    "Scope",
    "Specialist",
    "Tool",
    "ToolCandidate",
    "ToolContext",
    "ToolError",
    "ToolErrorKind",
    "ToolFailure",
    "ToolRegistry",
    "ToolResult",
    "call_tool",
    "tool",
]
