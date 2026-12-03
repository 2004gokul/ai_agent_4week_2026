"""OpenTelemetry GenAI-compatible span tracer exporting OTLP-style JSON traces."""

from __future__ import annotations

import json
import time
import uuid
import os
import contextvars
import functools
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from desk.security.pii import redact_pii_obj, redact_pii_text

_ACTIVE = contextvars.ContextVar("desk_active_tracer", default=None)
_SDK_TRACER = None


def trace_operation(name):
    """Instrument real calls while retaining the raw SDK and handwritten loop."""
    def decorate(fn):
        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            tracer = _ACTIVE.get()
            if tracer is None:
                tracer = GenAITracer()
            with tracer.start_span(name) as span:
                result = fn(*args, **kwargs)
                usage = getattr(result, "usage", None)
                if usage:
                    span.attributes.update({"gen_ai.request.model": usage.model,
                                            "gen_ai.usage.input_tokens": usage.input_tokens,
                                            "gen_ai.usage.output_tokens": usage.output_tokens,
                                            "desk.cost_usd": usage.estimated_cost_usd,
                                            "desk.latency_ms": usage.latency_ms})
                if getattr(result, "ok", True) is False:
                    span.status = "ERROR"
                return result
        return wrapped
    return decorate


@dataclass
class OTelSpan:
    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    start_time_ns: int
    end_time_ns: int = 0
    attributes: dict[str, Any] = field(default_factory=dict)
    status: str = "OK"
    error_message: str | None = None

    def to_otlp_dict(self) -> dict[str, Any]:
        return {
            "traceId": self.trace_id,
            "spanId": self.span_id,
            "parentSpanId": self.parent_span_id,
            "name": self.name,
            "startTimeUnixNano": self.start_time_ns,
            "endTimeUnixNano": self.end_time_ns,
            "attributes": self.attributes,
            "status": {"code": self.status, "message": self.error_message or ""},
        }


class GenAITracer:
    """Lightweight OTel GenAI tracer capturing trace_id, span_id, and GenAI attributes."""

    def __init__(self, traces_dir: Path | None = None) -> None:
        self.traces_dir = traces_dir
        self.spans: list[OTelSpan] = []
        self._stack = contextvars.ContextVar(f"desk_span_stack_{id(self)}", default=())
        global _SDK_TRACER
        if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") and _SDK_TRACER is None:
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace.export import BatchSpanProcessor
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            provider = TracerProvider(resource=Resource.create({"service.name": "meridian-desk"}))
            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
            _SDK_TRACER = provider.get_tracer("desk")

    @contextmanager
    def start_span(
        self,
        name: str,
        *,
        trace_id: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> Iterator[OTelSpan]:
        stack = self._stack.get()
        parent = stack[-1] if stack else None
        tid = trace_id or (parent.trace_id if parent else uuid.uuid4().hex)
        span = OTelSpan(
            trace_id=tid,
            span_id=uuid.uuid4().hex[:16],
            parent_span_id=parent.span_id if parent else None,
            name=name,
            start_time_ns=time.time_ns(),
            attributes=redact_pii_obj(dict(attributes or {})),
        )
        stack_token = self._stack.set((*stack, span))
        tracer_token = _ACTIVE.set(self)
        sdk_context = _SDK_TRACER.start_as_current_span(name) if _SDK_TRACER else None
        sdk_span = sdk_context.__enter__() if sdk_context else None
        try:
            yield span
        except Exception as exc:
            span.status = "ERROR"
            span.error_message = redact_pii_text(f"{type(exc).__name__}: {exc}")
            raise
        finally:
            span.attributes = redact_pii_obj(span.attributes)
            span.error_message = redact_pii_text(span.error_message or "")
            span.end_time_ns = time.time_ns()
            self._stack.reset(stack_token)
            _ACTIVE.reset(tracer_token)
            self.spans.append(span)
            if sdk_span:
                for key, value in span.attributes.items():
                    if isinstance(value, (str, bool, int, float)):
                        sdk_span.set_attribute(key, value)
                if span.status == "ERROR":
                    from opentelemetry.trace import Status, StatusCode
                    sdk_span.set_status(Status(StatusCode.ERROR, span.error_message))
                sdk_context.__exit__(None, None, None)

    def export_jsonl(self, filename: str = "otel_spans.jsonl") -> Path | None:
        if self.traces_dir is None:
            return None
        self.traces_dir.mkdir(parents=True, exist_ok=True)
        path = self.traces_dir / filename
        with path.open("a", encoding="utf-8") as f:
            for sp in self.spans:
                f.write(json.dumps(sp.to_otlp_dict()) + "\n")
        return path
