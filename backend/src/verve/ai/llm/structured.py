"""Structured outputs and tool calls: strict schemas, how a model is asked for them, and repairs.

`strict_schema` turns a Pydantic model's JSON schema strict: every object closed
(`additionalProperties: false`), every property required, the optional ones nullable instead,
defaults dropped and `$defs` kept. A model whose registry entry says `json_schema: strict` is sent
the schema as `response_format: {type: json_schema, json_schema: {name, schema, strict: true}}`;
one that says `object` gets `{type: json_object}` and the schema in a system message; one that
says `none` gets only the system message.

An answer that does not validate gets one repair call: the same request with the bad answer as
the assistant's turn and the validation errors (at most 1,000 characters) in a user turn. Tool
calls that could not be used get one repair round of the same kind: their arguments were not a
JSON object, or the provider found that they did not match the tool's parameters.
"""

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from pydantic import BaseModel, ValidationError

from verve.ai.llm.registry import JsonSchemaSupport, ModelSpec
from verve.ai.llm.types import LLMRequest, Message, MessageRole

# The validation errors a repair turn quotes, at most.
REPAIR_DETAIL_MAX: Final = 1000
SCHEMA_NAME_MAX: Final = 64
SCHEMA_NAME_UNSAFE: Final = re.compile(r"[^A-Za-z0-9_-]")
NULL_SCHEMA: Final = {"type": "null"}


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Return the strict JSON schema of a Pydantic model."""
    schema: dict[str, Any] = _strict(model.model_json_schema())
    return schema


def schema_name(model: type[BaseModel]) -> str:
    """Return the name a schema is sent under: the model's, in the characters providers take."""
    return SCHEMA_NAME_UNSAFE.sub("_", model.__name__)[:SCHEMA_NAME_MAX] or "answer"


def response_format(
    model: ModelSpec, name: str, schema: Mapping[str, Any]
) -> dict[str, Any] | None:
    """Return the `response_format` a model is sent for a structured call; `None` for none."""
    support = model.capabilities.json_schema
    if support is JsonSchemaSupport.STRICT:
        return {
            "type": "json_schema",
            "json_schema": {"name": name, "schema": dict(schema), "strict": True},
        }
    if support is JsonSchemaSupport.OBJECT:
        return {"type": "json_object"}
    return None


def schema_instruction(schema: Mapping[str, Any]) -> Message:
    """Return the system message that carries the schema to a model without strict support."""
    text = json.dumps(schema, sort_keys=True, separators=(",", ":"))
    return Message(
        role=MessageRole.SYSTEM,
        content="Answer with one JSON object, and nothing else, that matches this JSON "
        f"schema: {text}",
    )


def needs_schema_instruction(model: ModelSpec) -> bool:
    """Return whether a model gets the schema in a system message rather than enforced."""
    return model.capabilities.json_schema is not JsonSchemaSupport.STRICT


def validation_detail(invalid: ValidationError) -> str:
    """Return a validation error as a repair turn quotes it: where and what, cut to 1,000."""
    problems = "; ".join(
        f"{'.'.join(str(part) for part in error['loc']) or 'answer'}: {error['msg']}"
        for error in invalid.errors(include_url=False)
    )
    return problems[:REPAIR_DETAIL_MAX]


def repair_request(request: LLMRequest, answer: str, detail: str) -> LLMRequest:
    """Return the request again, with the invalid answer and what was wrong with it."""
    turns = [
        Message(role=MessageRole.ASSISTANT, content=answer),
        Message(
            role=MessageRole.USER,
            content=f"Your answer did not match the schema: {detail}. "
            "Answer again with the JSON only.",
        ),
    ]
    return request.model_copy(update={"messages": [*request.messages, *turns]})


def tool_repair_request(request: LLMRequest, answer: str, problems: Sequence[str]) -> LLMRequest:
    """Return the request again, with the answer and why its tool calls could not be used.

    Each problem names a call and what was wrong with it: arguments that are not a JSON object,
    or the provider's message on arguments that do not match the tool's parameters (or a tool
    the request does not offer). Together they are cut to 1,000 characters.
    """
    detail = "; ".join(problems)[:REPAIR_DETAIL_MAX]
    turns = [
        Message(role=MessageRole.ASSISTANT, content=answer),
        Message(
            role=MessageRole.USER,
            content=f"Your tool calls could not be used: {detail}. "
            "Call the tools again, with arguments that match each tool's parameters.",
        ),
    ]
    return request.model_copy(update={"messages": [*request.messages, *turns]})


def _strict(node: Any, *, nullable: bool = False) -> Any:
    """Return a schema node made strict; `nullable` adds null to what it admits."""
    if isinstance(node, list):
        return [_strict(item) for item in node]
    if not isinstance(node, dict):
        return node
    result = {key: _strict_value(key, value) for key, value in node.items() if key != "default"}
    if result.get("type") == "object" or "properties" in result:
        properties = result.get("properties", {})
        required = set(node.get("required", []))
        result["properties"] = {
            name: _strict(schema, nullable=name not in required)
            for name, schema in node.get("properties", {}).items()
        }
        result["required"] = list(properties)
        result["additionalProperties"] = False
    return _nullable(result) if nullable else result


def _strict_value(key: str, value: Any) -> Any:
    if key == "$defs" and isinstance(value, dict):
        return {name: _strict(schema) for name, schema in value.items()}
    if key in {"items", "anyOf", "allOf", "oneOf", "prefixItems"}:
        return _strict(value)
    return value


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a schema that also admits null, unless it already does."""
    options = schema.get("anyOf")
    if isinstance(options, list) and NULL_SCHEMA in options:
        return schema
    if schema.get("type") == "null":
        return schema
    return {"anyOf": [schema, dict(NULL_SCHEMA)]}
