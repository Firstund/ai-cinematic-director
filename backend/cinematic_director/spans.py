"""Group recorded position samples into spans and score a section.

The 2 second gap is only a way to draw the timeline. It is not a field in the
replay. A sample at t=0 is initial state and is not part of a span.
"""

from __future__ import annotations

from typing import Any

SPAN_GAP_MS = 2000

SPAN_GAP_NOTE = (
    "위치 샘플의 간격이 2초를 넘으면 줄을 나눕니다. "
    "이 2초는 화면에서 묶기 위한 기준이고, 리플레이에 적힌 값이 아닙니다."
)


def position_spans(samples: list[dict[str, Any]], gap_ms: int = SPAN_GAP_MS) -> list[dict[str, Any]]:
    times = sorted({int(sample["t"]) for sample in samples if int(sample.get("t", 0)) > 0})
    if not times:
        return []
    spans: list[dict[str, Any]] = []
    start = previous = times[0]
    count = 1
    for moment in times[1:]:
        if moment - previous > gap_ms:
            spans.append(_span(start, previous, count, gap_ms))
            start = moment
            count = 1
        else:
            count += 1
        previous = moment
    spans.append(_span(start, previous, count, gap_ms))
    return spans


def coverage(start_ms: int, end_ms: int, spans: list[dict[str, Any]]) -> str:
    """Return none, partial, or full for an inclusive section."""
    if start_ms >= end_ms:
        return "none"
    covered = False
    overlapped = False
    for span in spans:
        span_start = int(span["startMs"])
        span_end = int(span["endMs"])
        if span_start <= end_ms and span_end >= start_ms:
            overlapped = True
        if span_start <= start_ms and span_end >= end_ms:
            covered = True
    if covered:
        return "full"
    if overlapped:
        return "partial"
    return "none"


def _span(start: int, end: int, count: int, gap_ms: int) -> dict[str, Any]:
    return {
        "startMs": start,
        "endMs": end,
        "sampleCount": count,
        "grouping": "inferred_gap",
        "gapMs": gap_ms,
    }
