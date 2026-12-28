"""Verve's meter provider: built when metrics are on, and never installed as the global one.

A global provider would let any library record metrics of its own with labels nobody chose, so
Verve keeps its provider to itself and reaches it through `metrics()`. Every instrument keeps
cumulative totals; every histogram has the same buckets, 5 ms to 10 s. Nothing is pushed: a
scrape collects through the Prometheus text reader. This module loads only while metrics are on.
"""

from typing import Final

from opentelemetry.sdk.metrics import AlwaysOffExemplarFilter, MeterProvider
from opentelemetry.sdk.metrics import Histogram as HistogramInstrument
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource

import verve
from verve.metrics import MetricsService
from verve.metrics.instruments import BUCKETS, LiveMetrics
from verve.metrics.render import PrometheusTextReader

HISTOGRAM_VIEW: Final = View(
    instrument_type=HistogramInstrument,
    aggregation=ExplicitBucketHistogramAggregation(boundaries=BUCKETS),
)


def build_metrics(service: MetricsService) -> LiveMetrics:
    """Build a process's live metrics on a provider of its own.

    The provider keeps no exemplars (no trace ids beside the numbers) and registers no exit
    handler of its own: the process shuts the metrics down last.

    Args:
        service: The process the metrics come from, recorded as the resource's service name.

    Returns:
        The live metrics.
    """
    reader = PrometheusTextReader()
    resource = Resource({"service.name": service, "service.version": verve.__version__})
    provider = MeterProvider(
        metric_readers=[reader],
        resource=resource,
        exemplar_filter=AlwaysOffExemplarFilter(),
        shutdown_on_exit=False,
        views=[HISTOGRAM_VIEW],
    )
    return LiveMetrics(service, provider, reader)
