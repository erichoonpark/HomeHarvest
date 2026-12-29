"""Publish current-run health independently of the optional alert receiver."""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from scrape_reliability import complete, read_report


def make_status(previous, attempt, job_status, run_id, run_attempt, run_url):
    if job_status == "success" and not complete(attempt):
        job_status = "failure"
    published = attempt if job_status == "success" else previous
    return {
        "event": "homeharvest.daily_scrape",
        "idempotency_key": f"{run_id}:{run_attempt}",
        "pipeline_status": job_status,
        "run_url": run_url,
        "attempt_status": attempt.get("status", "missing"),
        "last_published_coverage": published.get("window_end") if complete(published) else None,
        "attempt_window_start": attempt.get("window_start"),
        "attempt_window_end": attempt.get("window_end"),
        "authorization_blocked": bool(attempt.get("authorization_blocked")),
        "reason": ("Pipeline did not complete/publish; see run and health artifact."
                   if job_status != "success" else None),
    }


def deliver(url, status, *, opener=urllib.request.urlopen, sleep=time.sleep):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Alert receiver must be an approved HTTPS URL")
    payload = json.dumps(status).encode("utf-8")
    request = urllib.request.Request(url, data=payload, method="POST",
        headers={"Content-Type": "application/json", "Idempotency-Key": status["idempotency_key"]})
    # Never follow redirects; the configured destination must accept the request itself.
    for attempt in range(3):
        try:
            with opener(request, timeout=10) as response:
                if not 200 <= response.status < 300:
                    raise RuntimeError("Alert receiver did not acknowledge")
                return
        except urllib.error.HTTPError as exc:
            if exc.code != 429 and not 500 <= exc.code < 600:
                raise RuntimeError(f"Alert receiver rejected delivery (HTTP {exc.code})") from None
        except (urllib.error.URLError, TimeoutError):
            pass
        if attempt < 2:
            sleep(2 ** attempt)
    raise RuntimeError("Alert receiver delivery failed after bounded retries")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    if sys.argv[1:] == ["--notify"]:
        status = read_report(os.environ["RUN_STATUS_PATH"])
        url = os.getenv("HOMEHARVEST_ALERT_WEBHOOK", "")
        if not url or not status:
            raise SystemExit("Alert receiver or current-run status missing; inspect workflow result.")
        try:
            deliver(url, status, opener=urllib.request.build_opener(NoRedirect()).open)
        except Exception:
            raise SystemExit("Alert delivery failed; inspect configured receiver independently.") from None
        return
    attempt = read_report(os.environ["ATTEMPT_REPORT_PATH"])
    previous = read_report(os.environ["BASELINE_REPORT_PATH"])
    status = make_status(previous, attempt, os.environ["PIPELINE_STATUS"],
                         os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"],
                         f'{os.environ["GITHUB_SERVER_URL"]}/{os.environ["GITHUB_REPOSITORY"]}/actions/runs/{os.environ["GITHUB_RUN_ID"]}')
    path = Path(os.environ["RUN_STATUS_PATH"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    line = f"Pipeline: {status['pipeline_status']}; attempt: {status['attempt_status']}; last published coverage: {status['last_published_coverage'] or 'unknown'}"
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as out:
        out.write("### Daily listing freshness\n\n" + line + "\n")
    if status["pipeline_status"] != "success":
        print("::error::Listing refresh unsuccessful; retained dataset is historical. Review run artifact.")
        if os.environ["PIPELINE_STATUS"] == "success":
            raise SystemExit(1)


if __name__ == "__main__":
    main()
