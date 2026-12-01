"""OpenTelemetry GenAI-compatible span tracer exporting OTLP-style JSON traces."""

from __future__ import annotations

import json
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from desk.security.pii import redact_pii_obj, redact_pii_text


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
        self._stack: list[OTelSpan] = []

    @contextmanager
    def start_span(
        self,
        name: str,
        *,
        trace_id: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> Iterator[OTelSpan]:
        parent = self._stack[-1] if self._stack else None
        tid = trace_id or (parent.trace_id if parent else uuid.uuid4().hex)
        span = OTelSpan(
            trace_id=tid,
            span_id=uuid.uuid4().hex[:16],
            parent_span_id=parent.span_id if parent else None,
            name=name,
            start_time_ns=time.time_ns(),
            attributes=redact_pii_obj(dict(attributes or {})),
        )
        self._stack.append(span)
        try:
            yield span
        except Exception as exc:
            span.status = "ERROR"
            span.error_message = redact_pii_text(f"{type(exc).__name__}: {exc}")
            raise
        finally:
            span.attributes = redact_pii_obj(span.attributes)
            span.end_time_ns = time.time_ns()
            self._stack.pop()
            self.spans.append(span)

    def export_jsonl(self, filename: str = "otel_spans.jsonl") -> Path | None:
        if self.traces_dir is None:
            return None
        self.traces_dir.mkdir(parents=True, exist_ok=True)
        path = self.traces_dir / filename
        with path.open("a", encoding="utf-8") as f:
            for sp in self.spans:
                f.write(json.dumps(sp.to_otlp_dict()) + "\n")
        return path
