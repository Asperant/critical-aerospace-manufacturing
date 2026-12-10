"""W3C trace-context propagation across HTTP, NATS and the event envelope (WP-OBS-002).

02 requires one trace to follow HTTP → Command → Event → Consumer. HTTP and NATS
both carry string headers, so the same calls serve both:

    headers: dict[str, str] = {}
    inject(headers)                                # producer: active span → traceparent
    with consumer_span("twin.apply", headers):     # consumer: continue that trace
        ...

The event envelope keeps only ``trace_id``. ``event_trace_id()`` gives the active
trace's W3C id for a new event (a fresh valid id when no span is active), and
``producer_span(name, trace_id)`` lets an asynchronous publisher such as the outbox
relay rejoin that trace later. A replayed event keeps its EventID and may get a new
processing trace (02 OBS-N4); a trace never stands in for a correlation (OBS-N1).

Malformed or missing context never fails the caller: the work starts a new root
trace. Needs the package's ``otel`` extra; without a configured SDK provider the
spans are OpenTelemetry's no-op spans, so services that do not export still work.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Iterator, Mapping, MutableMapping
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import (
    NonRecordingSpan,
    Span,
    SpanContext,
    SpanKind,
    TraceFlags,
)
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from opentelemetry.util.types import AttributeValue

W3C_TRACE_ID = re.compile(r"[0-9a-f]{32}")
_INVALID_TRACE_ID = "0" * 32
_PROPAGATOR = TraceContextTextMapPropagator()
_TRACER = "cap_observability.propagation"


def is_w3c_trace_id(value: object) -> bool:
    return (
        isinstance(value, str)
        and W3C_TRACE_ID.fullmatch(value) is not None
        and value != _INVALID_TRACE_ID
    )


def new_trace_id() -> str:
    """A random, valid W3C trace id (never all zeros)."""
    while True:
        value = secrets.token_hex(16)
        if value != _INVALID_TRACE_ID:
            return value


def current_trace_id() -> str | None:
    context = trace.get_current_span().get_span_context()
    return format(context.trace_id, "032x") if context.is_valid else None


def event_trace_id() -> str:
    """``trace_id`` for a new event: the active trace, else a fresh root id."""
    return current_trace_id() or new_trace_id()


def inject(carrier: MutableMapping[str, str]) -> None:
    """Write the active span's ``traceparent`` (and ``tracestate``) into headers."""
    _PROPAGATOR.inject(carrier)


def extract(carrier: Mapping[str, object] | None) -> Context:
    """The remote parent carried in headers; an empty context when absent or bad."""
    lowered = {
        str(key).lower(): value
        for key, value in (carrier or {}).items()
        if isinstance(value, str)
    }
    return _PROPAGATOR.extract(lowered, context=Context())


def continue_trace(trace_id: object) -> Context:
    """A parent context inside ``trace_id`` for work that kept only the trace id.

    The publishing span's id is not stored with the event, so a synthetic remote
    parent is used: the new span joins the trace without claiming a specific
    parent. A legacy non-W3C id gives an empty context, so the work starts its own
    root trace instead of joining whatever trace happens to be active.
    """
    if not is_w3c_trace_id(trace_id):
        return Context()
    parent = SpanContext(
        trace_id=int(str(trace_id), 16),
        span_id=int(secrets.token_hex(8), 16) or 1,
        is_remote=True,
        trace_flags=TraceFlags(TraceFlags.SAMPLED),
    )
    return trace.set_span_in_context(NonRecordingSpan(parent), Context())


@contextmanager
def _span(
    name: str,
    context: Context | None,
    kind: SpanKind,
    attributes: Mapping[str, AttributeValue],
) -> Iterator[Span]:
    tracer = trace.get_tracer(_TRACER)
    with tracer.start_as_current_span(
        name, context=context, kind=kind, attributes=dict(attributes)
    ) as span:
        yield span


@contextmanager
def server_span(
    name: str, headers: Mapping[str, object] | None, **attributes: AttributeValue
) -> Iterator[Span]:
    """Handle an incoming HTTP request inside the caller's trace."""
    with _span(name, extract(headers), SpanKind.SERVER, attributes) as span:
        yield span


@contextmanager
def consumer_span(
    name: str, headers: Mapping[str, object] | None, **attributes: AttributeValue
) -> Iterator[Span]:
    """Process a received message inside the publisher's trace."""
    with _span(name, extract(headers), SpanKind.CONSUMER, attributes) as span:
        yield span


@contextmanager
def producer_span(
    name: str, trace_id: object = None, **attributes: AttributeValue
) -> Iterator[Span]:
    """Publish inside the active trace, or inside ``trace_id`` when one is given."""
    context = continue_trace(trace_id) if trace_id is not None else None
    with _span(name, context, SpanKind.PRODUCER, attributes) as span:
        yield span
