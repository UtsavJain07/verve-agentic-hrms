"""The Prometheus text format (0.0.4): Verve renders it itself from the SDK's collected points.

`PrometheusTextReader` is a metric reader that collects only when asked (`render`), with
cumulative temporality for every instrument. Each family prints its `# HELP` and `# TYPE` lines,
then its samples in a stable order: a counter as `<name>_total`, a histogram as cumulative
`<name>_bucket{le="..."}` samples ending in `+Inf`, then `<name>_sum` and `<name>_count`, and
everything else as a gauge. Label values are escaped (backslash, double quote, newline). A family
with no sample yet is left out. `scrape_allowed` is the rule both endpoints (the API's and the
worker's) apply to a scrape's `Authorization` header.

This module loads only while metrics are on; it imports the SDK's metrics half, which redis-py
has already loaded in every process.
"""

import hmac
import math
import threading
from collections.abc import Iterator, Mapping, Sequence
from typing import Any, Final

from opentelemetry.sdk.metrics.export import (
    Gauge,
    Histogram,
    HistogramDataPoint,
    MetricReader,
    MetricsData,
    NumberDataPoint,
    Sum,
)

from verve.metrics.instruments import BY_NAME, Instrument

CONTENT_TYPE: Final = "text/plain; version=0.0.4; charset=utf-8"
INFINITY: Final = "+Inf"
BEARER: Final = "bearer"


def scrape_allowed(authorization: str | None, token: str | None) -> bool:
    """Tell whether a scrape may read the metrics: always without a token, else by its bearer.

    The presented value is compared with the token in constant time.

    Args:
        authorization: The scrape's `Authorization` header, if any.
        token: `METRICS_TOKEN`, or `None` when none is set.

    Returns:
        True when no token is set or the header is `Bearer <token>`.
    """
    if token is None:
        return True
    scheme, _, presented = (authorization or "").partition(" ")
    matches = hmac.compare_digest(presented.strip().encode(), token.encode())
    return scheme.lower() == BEARER and matches


class PrometheusTextReader(MetricReader):
    """A metric reader that renders what it collects in Prometheus's text format.

    It collects on demand only, never on a timer: a scrape calls `render`.
    """

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._collected: MetricsData | None = None

    def render(self) -> bytes:
        """Collect every instrument now and return the text exposition, in UTF-8."""
        with self._lock:
            self.collect()
            collected, self._collected = self._collected, None
        return render_text(collected).encode()

    def _receive_metrics(
        self,
        metrics_data: MetricsData,
        timeout_millis: float = 10_000,  # noqa: ARG002 - the SDK's signature
        **kwargs: Any,  # noqa: ARG002 - the SDK's signature
    ) -> None:
        self._collected = metrics_data

    def shutdown(self, timeout_millis: float = 30_000, **kwargs: Any) -> None:
        """Nothing to close: the reader holds no connection or thread."""


def render_text(collected: MetricsData | None) -> str:
    """Return the text exposition of collected metrics; only Verve's instruments are printed.

    Args:
        collected: What the reader collected, or `None` when nothing was.

    Returns:
        The families in name order, each with its help, type and samples; an empty text when
        nothing has a sample.
    """
    points: dict[str, list[Any]] = {}
    data_of: dict[str, Any] = {}
    for resource in collected.resource_metrics if collected is not None else ():
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                if metric.name in BY_NAME and metric.data.data_points:
                    points.setdefault(metric.name, []).extend(metric.data.data_points)
                    data_of[metric.name] = metric.data
    lines: list[str] = []
    for name in sorted(points):
        lines.extend(_family(BY_NAME[name], data_of[name], points[name]))
    return "".join(f"{line}\n" for line in lines)


def _family(instrument: Instrument, data: Any, points: Sequence[Any]) -> Iterator[str]:
    yield f"# HELP {instrument.family} {_escape_help(instrument.help)}"
    yield f"# TYPE {instrument.family} {instrument.exposition_type}"
    ordered = sorted(points, key=lambda point: _label_key(instrument, point.attributes))
    for point in ordered:
        labels = _labels(instrument, point.attributes)
        if isinstance(data, Histogram) and isinstance(point, HistogramDataPoint):
            yield from _histogram(instrument.name, labels, point)
        elif isinstance(data, Sum | Gauge) and isinstance(point, NumberDataPoint):
            yield f"{instrument.family}{_braces(labels)} {_number(point.value)}"


def _histogram(name: str, labels: list[str], point: HistogramDataPoint) -> Iterator[str]:
    """The cumulative bucket samples of one histogram point, then its sum and count."""
    running = 0
    for bound, count in zip(point.explicit_bounds, point.bucket_counts, strict=False):
        running += count
        yield f"{name}_bucket{_braces([*labels, _le(_number(bound))])} {running}"
    yield f"{name}_bucket{_braces([*labels, _le(INFINITY)])} {point.count}"
    yield f"{name}_sum{_braces(labels)} {_number(point.sum)}"
    yield f"{name}_count{_braces(labels)} {point.count}"


def _label_key(instrument: Instrument, attributes: Mapping[str, Any] | None) -> tuple[str, ...]:
    found = attributes or {}
    return tuple(str(found.get(label, "")) for label in instrument.labels)


def _labels(instrument: Instrument, attributes: Mapping[str, Any] | None) -> list[str]:
    """The point's labels as `name="value"`, in the instrument's order; others are left out."""
    found = attributes or {}
    return [
        f"{label}={_quoted(escape_label_value(str(found[label])))}"
        for label in instrument.labels
        if label in found
    ]


def _braces(labels: Sequence[str]) -> str:
    return "{" + ",".join(labels) + "}" if labels else ""


def _le(bound: str) -> str:
    return f"le={_quoted(bound)}"


def _quoted(text: str) -> str:
    return f'"{text}"'


def escape_label_value(value: str) -> str:
    """Escape a label value as the text format asks: backslash, double quote and newline."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _escape_help(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\n", "\\n")


def _number(value: float) -> str:
    """A sample value or bucket bound: whole numbers as integers, the rest as Python writes them."""
    if isinstance(value, int):
        return str(value)
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return INFINITY if value > 0 else "-Inf"
    return repr(float(value))
