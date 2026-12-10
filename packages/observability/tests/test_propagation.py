"""WP-OBS-002: one trace across HTTP → Command → Event → relay → NATS → consumer."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from cap_observability import propagation
from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import SpanKind

_EXPORTER = InMemorySpanExporter()


@pytest.fixture
def spans() -> Iterator[InMemorySpanExporter]:
    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        provider = TracerProvider()
        trace.set_tracer_provider(provider)
    if not getattr(provider, "_cap_test_exporter", False):
        provider.add_span_processor(SimpleSpanProcessor(_EXPORTER))
        provider._cap_test_exporter = True  # type: ignore[attr-defined]
    _EXPORTER.clear()
    yield _EXPORTER
    _EXPORTER.clear()


def by_name(exporter: InMemorySpanExporter) -> dict[str, ReadableSpan]:
    return {span.name: span for span in exporter.get_finished_spans()}


def span_id(span: ReadableSpan) -> int:
    assert span.context is not None
    return span.context.span_id


def parent_id(span: ReadableSpan) -> int | None:
    return span.parent.span_id if span.parent is not None else None


def trace_hex(span: ReadableSpan) -> str:
    assert span.context is not None
    return format(span.context.trace_id, "032x")


def test_one_trace_spans_the_closed_loop(spans: InMemorySpanExporter) -> None:
    tracer = trace.get_tracer("test")
    # Browser-facing BFF handles the request and calls Core over HTTP.
    with tracer.start_as_current_span("bff.request", kind=SpanKind.SERVER):
        http_headers: dict[str, str] = {}
        propagation.inject(http_headers)
    assert http_headers["traceparent"].startswith("00-")

    # Core continues the caller's trace and stamps the event it writes.
    with propagation.server_span("core.place_hold", http_headers):
        event = {"event_id": "e-1", "trace_id": propagation.event_trace_id()}

    # Later, in another process, the outbox relay publishes the stored event.
    nats_headers: dict[str, str] = {}
    with propagation.producer_span("relay.publish", event["trace_id"]):
        propagation.inject(nats_headers)

    # The Twin consumer processes it inside the same trace.
    with propagation.consumer_span("twin.apply", nats_headers):
        pass

    found = by_name(spans)
    assert set(found) == {
        "bff.request",
        "core.place_hold",
        "relay.publish",
        "twin.apply",
    }
    root = trace_hex(found["bff.request"])
    assert {trace_hex(s) for s in found.values()} == {root}
    assert event["trace_id"] == root
    # Synchronous hops are exact parent/child; the consumer's parent is the publish.
    assert parent_id(found["core.place_hold"]) == span_id(found["bff.request"])
    assert parent_id(found["twin.apply"]) == span_id(found["relay.publish"])
    assert found["core.place_hold"].kind is SpanKind.SERVER
    assert found["relay.publish"].kind is SpanKind.PRODUCER
    assert found["twin.apply"].kind is SpanKind.CONSUMER


def test_an_event_without_an_active_span_gets_a_fresh_valid_trace() -> None:
    first, second = propagation.event_trace_id(), propagation.event_trace_id()
    assert propagation.is_w3c_trace_id(first) and propagation.is_w3c_trace_id(second)
    assert first != second


@pytest.mark.parametrize(
    "headers",
    [
        None,
        {},
        {"traceparent": "garbage"},
        {"traceparent": "00-00000000000000000000000000000000-0000000000000001-01"},
        {"traceparent": "00-0af7651916cd43dd8448eb211c80319c-0000000000000000-01"},
        {"TRACEPARENT": None},  # type: ignore[dict-item]
    ],
    ids=["none", "empty", "garbage", "zero-trace", "zero-span", "non-string"],
)
def test_bad_or_missing_context_starts_a_new_root(
    spans: InMemorySpanExporter, headers: dict[str, str] | None
) -> None:
    with propagation.consumer_span("twin.apply", headers):
        pass
    (span,) = spans.get_finished_spans()
    assert span.parent is None
    assert propagation.is_w3c_trace_id(trace_hex(span))


def test_header_names_are_matched_case_insensitively(
    spans: InMemorySpanExporter,
) -> None:
    carried = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
    with propagation.consumer_span("twin.apply", {"Traceparent": carried}):
        pass
    (span,) = spans.get_finished_spans()
    assert trace_hex(span) == "0af7651916cd43dd8448eb211c80319c"


@pytest.mark.parametrize(
    "legacy", ["4b6f0a0e-2f1c-4c1e-9a55-2d3c8e1f0a11", "", None, 7]
)
def test_a_legacy_event_trace_id_does_not_join_a_foreign_trace(
    spans: InMemorySpanExporter, legacy: object
) -> None:
    tracer = trace.get_tracer("test")
    carried = legacy if legacy is not None else ""
    with (
        tracer.start_as_current_span("unrelated"),
        propagation.producer_span("relay.publish", carried),
    ):
        pass
    found = by_name(spans)
    assert found["relay.publish"].parent is None
    assert trace_hex(found["relay.publish"]) != trace_hex(found["unrelated"])


def test_continue_trace_keeps_the_events_trace_id(spans: InMemorySpanExporter) -> None:
    stored = propagation.new_trace_id()
    with propagation.producer_span("relay.publish", stored):
        headers: dict[str, str] = {}
        propagation.inject(headers)
    assert headers["traceparent"].split("-")[1] == stored
    (span,) = spans.get_finished_spans()
    assert trace_hex(span) == stored
