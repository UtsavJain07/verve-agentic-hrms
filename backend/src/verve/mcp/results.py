"""The shapes of a `tools/call` result: a read's data, a change's report, a refusal or a failure.

A read's result carries its data twice: as structured content, and as the same JSON in a text
block. A change's result starts with a sentence saying where it stands, then the report as JSON.
Text from documents and resumes is defused before it leaves (`datamark.defuse`), so a planted
`<data>` tag cannot close the datamark a model reading the result relies on.
"""

import json
from typing import Any

from verve.ai.guardrails.datamark import defuse
from verve.mcp.protocol import CallToolResult, TextContent
from verve.mcp.schemas import McpActionReport, McpCallStatus, McpResult


def as_json(value: Any) -> str:
    """Return a value as the JSON a text block carries: compact, non-ASCII kept."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def defused(value: Any) -> Any:
    """Return JSON data with every string defused, at any depth."""
    if isinstance(value, str):
        return defuse(value)
    if isinstance(value, list):
        return [defused(item) for item in value]
    if isinstance(value, dict):
        return {key: defused(item) for key, item in value.items()}
    return value


def data_result(data: dict[str, Any], *, guard_flagged: bool = False) -> McpResult:
    """Return a read's result: its data as structured content and as the same JSON in text."""
    safe = defused(data)
    return McpResult(
        result=CallToolResult(content=[TextContent(text=as_json(safe))], structured_content=safe),
        status=McpCallStatus.OK,
        guard_flagged=guard_flagged,
    )


def failure_result(
    message: str,
    *,
    error_code: str,
    status: McpCallStatus = McpCallStatus.ERROR,
    guard_flagged: bool = False,
) -> McpResult:
    """Return a call that ended without data: the message, marked as an error."""
    return McpResult(
        result=CallToolResult(content=[TextContent(text=message)], is_error=True),
        status=status,
        error_code=error_code,
        guard_flagged=guard_flagged,
    )


def report_result(report: McpActionReport, *, is_error: bool = False) -> CallToolResult:
    """Return a change's result: a sentence, then its report as JSON and as structured content."""
    data = report.model_dump(mode="json")
    sentence = report.message or report.summary
    return CallToolResult(
        content=[TextContent(text=sentence), TextContent(text=as_json(data))],
        structured_content=data,
        is_error=is_error,
    )
