from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True)
class OTelSpanEvidence:
    trace_id: str
    span_id: str
    name: str
    status_code: str
    end_time_unix_nano: int
    attributes: dict[str, Any]


@dataclass(frozen=True)
class OTelValidationResult:
    valid: bool
    fresh_span_count: int
    error_span_count: int
    matched_workload: str | None
    reasons: tuple[str, ...]


def validate_otel_spans(
    spans: list[OTelSpanEvidence],
    *,
    now: datetime | None = None,
    max_age_seconds: int = 120,
    expected_workload: str | None = None,
) -> OTelValidationResult:
    if not spans:
        return OTelValidationResult(
            valid=False,
            fresh_span_count=0,
            error_span_count=0,
            matched_workload=None,
            reasons=("No OpenTelemetry spans supplied.",),
        )

    reference_time = now or datetime.now(timezone.utc)
    now_ns = int(reference_time.timestamp() * 1_000_000_000)
    max_age_ns = max_age_seconds * 1_000_000_000

    reasons: list[str] = []
    fresh_count = 0
    error_count = 0
    matched_workload: str | None = None

    for span in spans:
        if len(span.trace_id) != 32 or len(span.span_id) != 16:
            reasons.append(f"Invalid trace/span identifier on span {span.name!r}.")
            continue

        age_ns = now_ns - span.end_time_unix_nano
        if age_ns < 0 or age_ns > max_age_ns:
            reasons.append(f"Span {span.name!r} is outside freshness window ({max_age_seconds}s).")
            continue

        fresh_count += 1
        if span.status_code.upper() == "ERROR":
            error_count += 1

        workload_attr = (
            span.attributes.get("kubeflow.trainjob.name")
            or span.attributes.get("kubeflow.pipeline.run_id")
            or span.attributes.get("k8s.deployment.name")
        )
        if workload_attr:
            if expected_workload is None or workload_attr == expected_workload:
                matched_workload = str(workload_attr)

    if fresh_count == 0:
        reasons.append("No fresh OpenTelemetry spans passed validation.")
    if error_count == 0:
        reasons.append("No ERROR status spans found to corroborate incident.")
    if expected_workload is not None and matched_workload != expected_workload:
        reasons.append(f"No span matched expected workload {expected_workload!r}.")

    return OTelValidationResult(
        valid=len(reasons) == 0,
        fresh_span_count=fresh_count,
        error_span_count=error_count,
        matched_workload=matched_workload,
        reasons=tuple(reasons),
    )
