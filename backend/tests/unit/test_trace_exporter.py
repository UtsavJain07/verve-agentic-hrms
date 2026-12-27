"""The JSON-lines span exporter: a line per span, a file per day, a new one past 20 MB, 7 kept."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExportResult
from opentelemetry.trace import SpanContext, Status, StatusCode, TraceFlags

from verve.ai.tracing.exporter import (
    FILE_MAX_BYTES,
    FILES_KEPT,
    JsonlSpanExporter,
    span_line,
)

TRACE: Final = 0x0123456789ABCDEF0123456789ABCDEF
RESOURCE: Final = Resource({"service.name": "verve-api", "service.version": "0.9.0", "host": "x"})
DAY_ONE: Final = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)
DAY_TWO: Final = datetime(2026, 12, 25, 0, 0, 1, tzinfo=UTC)
LINE_KEYS: Final = {
    "trace_id",
    "span_id",
    "parent_span_id",
    "name",
    "start_ns",
    "end_ns",
    "status",
    "attributes",
    "resource",
}


def nanos(at: datetime) -> int:
    return int(at.timestamp()) * 1_000_000_000


def context(span_id: int) -> SpanContext:
    return SpanContext(TRACE, span_id, is_remote=False, trace_flags=TraceFlags(TraceFlags.SAMPLED))


def finished(
    span_id: int = 1,
    *,
    parent: int | None = None,
    at: datetime = DAY_ONE,
    name: str = "llm.call",
    attributes: dict[str, str | int | bool] | None = None,
) -> ReadableSpan:
    end = nanos(at)
    return ReadableSpan(
        name=name,
        context=context(span_id),
        parent=None if parent is None else context(parent),
        resource=RESOURCE,
        attributes=attributes or {"verve.purpose": "synthesize"},
        status=Status(StatusCode.OK),
        start_time=end - 5_000_000,
        end_time=end,
    )


def lines(directory: Path) -> list[dict[str, object]]:
    return [
        json.loads(line)
        for path in sorted(directory.glob("spans-*.jsonl"))
        for line in path.read_text().splitlines()
    ]


def test_the_defaults_are_twenty_megabytes_and_seven_files(tmp_path: Path) -> None:
    exporter = JsonlSpanExporter(tmp_path)

    assert (FILE_MAX_BYTES, FILES_KEPT) == (20 * 1024 * 1024, 7)
    assert (exporter.max_bytes, exporter.keep) == (FILE_MAX_BYTES, FILES_KEPT)


def test_each_span_is_one_json_object_with_its_ids_times_status_and_service(
    tmp_path: Path,
) -> None:
    exporter = JsonlSpanExporter(tmp_path)

    result = exporter.export([finished(2, parent=1), finished(1)])
    exporter.shutdown()

    assert result is SpanExportResult.SUCCESS
    child, parent = lines(tmp_path)
    assert set(child) == LINE_KEYS
    assert child["trace_id"] == f"{TRACE:032x}"
    assert (child["span_id"], child["parent_span_id"]) == (f"{2:016x}", f"{1:016x}")
    assert parent["parent_span_id"] is None
    assert (child["name"], child["status"]) == ("llm.call", "ok")
    assert child["end_ns"] == nanos(DAY_ONE)
    assert child["start_ns"] == nanos(DAY_ONE) - 5_000_000
    assert child["attributes"] == {"verve.purpose": "synthesize"}
    assert child["resource"] == {"service.name": "verve-api", "service.version": "0.9.0"}


def test_the_file_is_named_after_the_day_the_span_ended(tmp_path: Path) -> None:
    exporter = JsonlSpanExporter(tmp_path)

    exporter.export([finished(at=DAY_ONE), finished(2, at=DAY_TWO)])
    exporter.shutdown()

    assert [path.name for path in exporter.files()] == [
        "spans-20261224-1.jsonl",
        "spans-20261225-1.jsonl",
    ]


def test_a_new_file_starts_once_the_next_line_would_pass_the_limit(tmp_path: Path) -> None:
    size = len(json.dumps(span_line(finished()), separators=(",", ":"))) + 1
    exporter = JsonlSpanExporter(tmp_path, max_bytes=size * 2)

    exporter.export([finished(n) for n in range(1, 6)])
    exporter.shutdown()

    files = exporter.files()
    assert [path.name for path in files] == [f"spans-20261224-{n}.jsonl" for n in (1, 2, 3)]
    assert [len(path.read_text().splitlines()) for path in files] == [2, 2, 1]
    assert all(path.stat().st_size <= size * 2 for path in files)


def test_a_line_larger_than_the_limit_gets_a_file_of_its_own(tmp_path: Path) -> None:
    exporter = JsonlSpanExporter(tmp_path, max_bytes=10)

    exporter.export([finished(1), finished(2)])
    exporter.shutdown()

    assert len(exporter.files()) == 2


def test_only_the_newest_files_are_kept(tmp_path: Path) -> None:
    exporter = JsonlSpanExporter(tmp_path, max_bytes=10, keep=3)

    exporter.export([finished(n) for n in range(1, 8)])
    exporter.shutdown()

    assert [path.name for path in exporter.files()] == [
        f"spans-20261224-{n}.jsonl" for n in (5, 6, 7)
    ]
    assert [line["span_id"] for line in lines(tmp_path)] == [f"{n:016x}" for n in (5, 6, 7)]


def test_a_new_exporter_goes_on_in_the_days_newest_file_while_it_has_room(
    tmp_path: Path,
) -> None:
    first = JsonlSpanExporter(tmp_path)
    first.export([finished(1)])
    first.shutdown()

    second = JsonlSpanExporter(tmp_path)
    second.export([finished(2)])
    second.shutdown()

    assert [path.name for path in second.files()] == ["spans-20261224-1.jsonl"]
    assert len(lines(tmp_path)) == 2


def test_a_full_file_is_not_written_to_again(tmp_path: Path) -> None:
    first = JsonlSpanExporter(tmp_path, max_bytes=10)
    first.export([finished(1)])
    first.shutdown()

    second = JsonlSpanExporter(tmp_path, max_bytes=10)
    second.export([finished(2)])
    second.shutdown()

    assert [path.name for path in second.files()] == [
        "spans-20261224-1.jsonl",
        "spans-20261224-2.jsonl",
    ]


def test_other_files_in_the_folder_are_left_alone(tmp_path: Path) -> None:
    other = tmp_path / "notes.txt"
    other.write_text("kept")
    exporter = JsonlSpanExporter(tmp_path, max_bytes=10, keep=1)

    exporter.export([finished(1), finished(2)])
    exporter.shutdown()

    assert other.read_text() == "kept"
    assert len(exporter.files()) == 1


def test_after_shutdown_a_batch_is_refused(tmp_path: Path) -> None:
    exporter = JsonlSpanExporter(tmp_path)
    exporter.shutdown()

    assert exporter.export([finished()]) is SpanExportResult.FAILURE
    assert exporter.files() == []


def test_a_folder_that_cannot_be_written_fails_without_raising(tmp_path: Path) -> None:
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where the folder should be")
    exporter = JsonlSpanExporter(blocked / "spans")

    assert exporter.export([finished()]) is SpanExportResult.FAILURE
    assert exporter.force_flush()


def test_flushing_writes_what_is_buffered(tmp_path: Path) -> None:
    exporter = JsonlSpanExporter(tmp_path)
    exporter.export([finished()])

    assert exporter.force_flush()
    assert len(lines(tmp_path)) == 1
    exporter.shutdown()


def test_the_folder_is_created_when_missing(tmp_path: Path) -> None:
    exporter = JsonlSpanExporter(tmp_path / "a" / "b")

    exporter.export([finished()])
    exporter.shutdown()

    assert len(lines(tmp_path / "a" / "b")) == 1
