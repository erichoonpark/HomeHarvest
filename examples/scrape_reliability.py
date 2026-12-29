"""Pure, network-free checks for daily coverage and freshness."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

SCOPES = ("Palm Springs, CA", "Bermuda Dunes, CA", "Indio, CA")
MAX_AGE = timedelta(hours=48)


def read_report(path: str | Path) -> dict:
    try:
        report = json.loads(Path(path).read_text(encoding="utf-8"))
        return report if isinstance(report, dict) else {}
    except (OSError, ValueError):
        return {}


def timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Missing timestamp")
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("Timestamp has no timezone")
    return result


def complete(report: dict, scopes=SCOPES) -> bool:
    """A successful zero is valid only when every expected request completed."""
    try:
        items = report["scope_results"]
        if report["status"] != "success" or report.get("failure_reason"):
            return False
        if len(items) != len(scopes) or {i["scope"] for i in items} != set(scopes):
            return False
        for i in items:
            results = i["listing_type_results"]
            if len(results) != 1 or results[0]["listing_type"] != "for_sale":
                return False
            if "error" not in results[0] or results[0]["error"] is not None:
                return False
            if not isinstance(results[0]["fetched_rows"], int) or results[0]["fetched_rows"] < 0:
                return False
        return timestamp(report["window_start"]) <= timestamp(report["window_end"]) <= timestamp(report["batch_run_at"])
    except (KeyError, ValueError, TypeError, AttributeError):
        return False


def coverage_error(previous: dict, start: datetime, end: datetime) -> str | None:
    if not complete(previous):
        return "No verified complete last-success watermark; reconcile an authorized baseline first."
    covered = timestamp(previous["window_end"])
    if start > covered + timedelta(seconds=1):
        return f"Uncovered interval after {covered.isoformat()} before {start.isoformat()}; authorized backfill required."
    if end < covered:
        return "Window predates committed coverage; do not rewind the daily watermark."
    return None


def freshness(report: dict, now: datetime) -> dict:
    if not complete(report):
        return {"status": "unknown", "covered_through": None, "last_success_at": None}
    covered = timestamp(report["window_end"])
    observed = timestamp(report["batch_run_at"])
    valid = covered <= observed <= now and now - covered <= MAX_AGE
    return {"status": "fresh" if valid else "stale",
            "covered_through": covered.isoformat(), "last_success_at": observed.isoformat()}
