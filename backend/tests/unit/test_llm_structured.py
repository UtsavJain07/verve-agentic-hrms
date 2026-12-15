"""Strict schemas, how each model is asked for structured answers, and repair turns."""

from typing import Final

import pytest
from pydantic import BaseModel, ValidationError

from verve.ai.llm.registry import load_registry
from verve.ai.llm.structured import (
    REPAIR_DETAIL_MAX,
    needs_schema_instruction,
    repair_request,
    response_format,
    schema_instruction,
    schema_name,
    strict_schema,
    tool_repair_request,
    validation_detail,
)
from verve.ai.llm.types import BudgetClass, LLMRequest, MessageRole, PromptRef, Purpose, Tier

REGISTRY: Final = load_registry()


class Citation(BaseModel):
    source: int
    quote: str | None = None


class Verdict(BaseModel):
    supported: bool
    reason: str = "none given"
    citations: list[Citation] = []


def request() -> LLMRequest:
    return LLMRequest(
        purpose=Purpose.GROUND,
        tier=Tier.FAST,
        prompt=PromptRef(id="test.verify", version=1),
        budget_class=BudgetClass.INTERACTIVE,
    )


def test_a_strict_schema_closes_every_object_and_requires_every_property() -> None:
    schema = strict_schema(Verdict)

    assert schema["additionalProperties"] is False
    assert schema["required"] == ["supported", "reason", "citations"]
    citation = schema["$defs"]["Citation"]
    assert citation["additionalProperties"] is False
    assert citation["required"] == ["source", "quote"]
    assert "default" not in str(schema)


def test_optional_properties_become_nullable_and_required_ones_do_not() -> None:
    schema = strict_schema(Verdict)

    assert schema["properties"]["supported"] == {"title": "Supported", "type": "boolean"}
    assert {"type": "null"} in schema["properties"]["reason"]["anyOf"]
    # Already nullable: not wrapped twice.
    quote = strict_schema(Citation)["properties"]["quote"]
    assert quote["anyOf"].count({"type": "null"}) == 1


def test_a_strict_model_is_sent_the_schema_as_a_strict_response_format() -> None:
    strict = REGISTRY.models["openai/gpt-oss-20b"]
    schema = strict_schema(Verdict)

    assert response_format(strict, "Verdict", schema) == {
        "type": "json_schema",
        "json_schema": {"name": "Verdict", "schema": schema, "strict": True},
    }
    assert not needs_schema_instruction(strict)


def test_an_object_model_gets_json_mode_and_the_schema_in_a_system_message() -> None:
    qwen = REGISTRY.models["qwen/qwen3.8-27b"]
    schema = strict_schema(Verdict)

    instruction = schema_instruction(schema)

    assert response_format(qwen, "Verdict", schema) == {"type": "json_object"}
    assert needs_schema_instruction(qwen)
    assert instruction.role is MessageRole.SYSTEM
    assert '"supported"' in instruction.content


def test_a_model_without_json_support_gets_no_response_format() -> None:
    guard = REGISTRY.models["meta-llama/llama-prompt-guard-2-86m"]

    assert response_format(guard, "Verdict", strict_schema(Verdict)) is None
    assert needs_schema_instruction(guard)


def test_schema_names_keep_only_the_characters_providers_take() -> None:
    class Odd(BaseModel):
        x: int

    Odd.__name__ = "Odd name.v2"

    assert schema_name(Verdict) == "Verdict"
    assert schema_name(Odd) == "Odd_name_v2"


def test_a_validation_detail_says_where_and_what_cut_to_a_thousand_characters() -> None:
    with pytest.raises(ValidationError) as invalid:
        Verdict.model_validate_json('{"supported": "maybe", "citations": [{"source": "x"}]}')
    with pytest.raises(ValidationError) as huge:
        Verdict.model_validate_json("[" + "1," * 2000 + "1]")

    detail = validation_detail(invalid.value)

    assert detail.startswith("supported: Input should be a valid boolean")
    assert "citations.0.source: " in detail
    assert len(validation_detail(huge.value)) <= REPAIR_DETAIL_MAX


def test_a_repair_turn_follows_the_request_with_the_answer_and_its_errors() -> None:
    repaired = repair_request(request(), '{"supported": "maybe"}', "supported: not a boolean")
    tools = tool_repair_request(request(), "", ["search: the arguments are not JSON"])

    answer, problem = repaired.messages
    assert (answer.role, answer.content) == (MessageRole.ASSISTANT, '{"supported": "maybe"}')
    assert problem.content == (
        "Your answer did not match the schema: supported: not a boolean. "
        "Answer again with the JSON only."
    )
    assert tools.messages[-1].content == (
        "Your tool calls could not be used: search: the arguments are not JSON. "
        "Call the tools again, with arguments that match each tool's parameters."
    )
    assert repaired.prompt == request().prompt


def test_a_tool_repair_turn_quotes_the_provider_s_message_and_the_raw_output() -> None:
    message = (
        "tool call validation failed: parameters for tool list_my_payslips did not match "
        "schema: errors: [`/fy`: '2026' does not match pattern]"
    )
    raw = '{"name": "list_my_payslips", "arguments": {"fy": "2026"}}'

    repaired = tool_repair_request(request(), raw, [message, "y" * 2000])

    answer, problem = repaired.messages[-2:]
    opening = "Your tool calls could not be used: "
    closing = ". Call the tools again, with arguments that match each tool's parameters."
    assert (answer.role, answer.content) == (MessageRole.ASSISTANT, raw)
    assert problem.role is MessageRole.USER
    assert problem.content.startswith(f"{opening}{message}; yyy")
    assert problem.content.endswith(closing)
    assert len(problem.content) == len(opening) + REPAIR_DETAIL_MAX + len(closing)
