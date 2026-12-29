"""Deterministic incident regressions. No requests, credential use or workflows."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace, ModuleType
import unittest
from unittest.mock import Mock, patch
import urllib.error

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "examples"), str(ROOT / "scripts")]
import scrape_reliability as reliability
import daily_scrape_status as alerts
import scrape_listings_core as ingest
import str_suitability_filters as str_fit
import coc_dashboard
from homeharvest.exceptions import AuthenticationError
from homeharvest.core.scrapers.realtor import RealtorScraper


def good_report():
    return {
        "status": "success", "failure_reason": None,
        "window_start": "2026-11-30T00:00:00-08:00",
        "window_end": "2026-12-02T23:59:59-08:00",
        "batch_run_at": "2026-12-03T07:50:02-08:00",
        "combined_total_rows": 3636,
        "scope_results": [{"scope": name, "listing_type_results": [
            {"listing_type": "for_sale", "fetched_rows": 0, "error": None}
        ]} for name in reliability.SCOPES],
    }


class CoverageTests(unittest.TestCase):
    def test_failure_or_partial_or_missing_scope_never_counts_as_complete(self):
        for mutate in (
            lambda r: r.update(status="failure"),
            lambda r: r["scope_results"].pop(),
            lambda r: r["scope_results"][2]["listing_type_results"][0].update(error="403"),
            lambda r: r.update(window_end="not a date"),
            lambda r: r.update(batch_run_at="2026-12-03T07:50:02"),
        ):
            r = good_report()
            mutate(r)
            self.assertFalse(reliability.complete(r))
        self.assertTrue(reliability.complete(good_report()))  # verified empty

    def test_rolling_window_cannot_skip_gap_or_rewind(self):
        r = good_report()
        dt = reliability.timestamp
        self.assertIn("Uncovered", reliability.coverage_error(
            r, dt("2026-12-26T00:00:00-08:00"), dt("2026-12-28T23:59:59-08:00")))
        self.assertIsNone(reliability.coverage_error(
            r, dt("2026-12-03T00:00:00-08:00"), dt("2026-12-28T23:59:59-08:00")))
        self.assertIn("rewind", reliability.coverage_error(
            r, dt("2026-12-01T00:00:00-08:00"), dt("2026-12-01T23:59:59-08:00")))

    def test_age_is_source_coverage_not_build_timestamp(self):
        r = good_report()
        self.assertEqual(reliability.freshness(r, reliability.timestamp("2026-12-03T08:00:00-08:00"))["status"], "fresh")
        self.assertEqual(reliability.freshness(r, reliability.timestamp("2026-12-29T12:00:00-08:00"))["status"], "stale")
        self.assertEqual(reliability.freshness({}, datetime.now(timezone.utc))["status"], "unknown")
        self.assertEqual(reliability.freshness(r, reliability.timestamp("2026-12-01T00:00:00-08:00"))["status"], "stale")


class ScraperTests(unittest.TestCase):
    def test_auth_denials_are_terminal_even_with_existing_proxy_setting(self):
        for status in (401, 403):
            for proxy in (None, {"https": "configured"}):
                scraper = RealtorScraper.__new__(RealtorScraper)
                scraper.proxies = proxy
                scraper.location = "Palm Springs, CA"
                response = Mock(status_code=status)
                with patch("homeharvest.core.scrapers.realtor.requests.post", return_value=response) as post:
                    with self.assertRaises(AuthenticationError):
                        scraper.handle_location()
                    self.assertEqual(post.call_count, 1)
                    response.json.assert_not_called()

    def test_graphql_authorization_error_is_terminal(self):
        scraper = RealtorScraper.__new__(RealtorScraper)
        scraper.proxies = None
        scraper.location = "Palm Springs, CA"
        response = Mock(status_code=200)
        response.json.return_value = {"data": None, "errors": [{"extensions": {"code": "FORBIDDEN"}}]}
        with patch("homeharvest.core.scrapers.realtor.requests.post", return_value=response) as post:
            with self.assertRaises(AuthenticationError):
                scraper.handle_location()
            self.assertEqual(post.call_count, 1)

    def test_graphql_error_is_not_empty_success(self):
        scraper = RealtorScraper.__new__(RealtorScraper)
        scraper.proxies = None
        response = Mock(status_code=200)
        response.json.return_value = {"data": {"homeSearch": None}, "errors": [{"message": "denied"}]}
        with patch("homeharvest.core.scrapers.realtor.requests.post", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "incomplete"):
                scraper._graphql_post("query X{}", {}, "X")


class IngestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.csv, self.xlsx = self.root / "combined.csv", self.root / "combined.xlsx"
        existing = pd.DataFrame([{"property_id": "123", "status": "FOR_SALE"}])
        existing.to_csv(self.csv, index=False)
        existing.to_excel(self.xlsx, index=False)
        self.original = [p.read_bytes() for p in (self.csv, self.xlsx)]
        self.baseline = self.root / "baseline.json"
        self.baseline.write_text(json.dumps(good_report()))
        self.report = self.root / "current.json"
        self.args = SimpleNamespace(run_date="2026-12-04", date_from=None, date_to=None,
                                    lookback_days=3, allow_empty_incremental=True,
                                    health_report_output=str(self.report),
                                    last_success_report=str(self.baseline))
        for key, value in {"OUTPUT_DIR": self.root, "COMBINED_CSV_PATH": self.csv,
                           "COMBINED_XLSX_PATH": self.xlsx}.items():
            p = patch.object(ingest, key, value)
            p.start()
            self.addCleanup(p.stop)

    def assert_preserved(self):
        self.assertEqual([p.read_bytes() for p in (self.csv, self.xlsx)], self.original)
        self.assertEqual(json.loads(self.baseline.read_text()), good_report())

    def test_dec28_partial_empty_then_denial_fails(self):
        denied = AuthenticationError("403", response=None)
        with patch.object(ingest, "get_property_details", side_effect=[pd.DataFrame(), pd.DataFrame(), denied]):
            with self.assertRaisesRegex(RuntimeError, "Incomplete coverage"):
                ingest.run_incremental_mode(self.args)
        report = json.loads(self.report.read_text())
        self.assertEqual(report["status"], "failure")
        self.assertTrue(report["authorization_blocked"])
        self.assert_preserved()

    def test_first_denial_stops_remaining_requests_and_keeps_outputs(self):
        with patch.object(ingest, "get_property_details", side_effect=AuthenticationError("403", response=None)) as get:
            with self.assertRaisesRegex(RuntimeError, "Incomplete coverage"):
                ingest.run_incremental_mode(self.args)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(len(json.loads(self.report.read_text())["scope_results"]), 3)
        self.assert_preserved()

    def test_gap_blocks_before_network(self):
        self.args.run_date = "2026-12-29"
        with patch.object(ingest, "get_property_details") as get:
            with self.assertRaisesRegex(RuntimeError, "Uncovered interval"):
                ingest.run_incremental_mode(self.args)
        get.assert_not_called()
        self.assert_preserved()

    def test_verified_empty_advances_attempt_but_does_not_touch_data(self):
        with patch.object(ingest, "get_property_details", return_value=pd.DataFrame()) as get:
            ingest.run_incremental_mode(self.args)
        self.assertEqual(get.call_count, 3)
        self.assertTrue(reliability.complete(json.loads(self.report.read_text())))
        self.assert_preserved()


class AlertTests(unittest.TestCase):
    def test_scoring_failure_does_not_claim_publication(self):
        previous = good_report()
        attempt = copy.deepcopy(previous)
        attempt.update(window_end="2026-12-03T23:59:59-08:00", batch_run_at="2026-12-04T08:00:00-08:00")
        state = alerts.make_status(previous, attempt, "failure", "1", "2", "https://github.com/run")
        self.assertEqual(state["last_published_coverage"], previous["window_end"])
        self.assertEqual(state["pipeline_status"], "failure")
        self.assertEqual(state["idempotency_key"], "1:2")

    def test_missing_or_invalid_attempt_cannot_report_healthy(self):
        self.assertEqual(alerts.make_status(good_report(), {}, "success", "1", "1", "url")["pipeline_status"], "failure")

    def test_delivery_410_is_terminal_and_503_is_retried(self):
        state = {"idempotency_key": "1:1"}
        err = lambda code: urllib.error.HTTPError("https://example.invalid", code, "error", None, None)
        with self.assertRaisesRegex(RuntimeError, "410"):
            opener = Mock(side_effect=err(410))
            alerts.deliver("https://example.invalid", state, opener=opener, sleep=lambda _: None)
        self.assertEqual(opener.call_count, 1)
        response = Mock()
        response.__enter__ = Mock(return_value=SimpleNamespace(status=204))
        response.__exit__ = Mock(return_value=None)
        opener = Mock(side_effect=[err(503), response])
        alerts.deliver("https://example.invalid", state, opener=opener, sleep=lambda _: None)
        self.assertEqual(opener.call_count, 2)


class ScoringDashboardTests(unittest.TestCase):
    def test_mixed_property_ids_merge_without_dropping_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assumptions.json"
            path.write_text("{}")
            fake = ModuleType("coc_scorecard")
            fake.score_properties = lambda *_a, **_k: pd.DataFrame({"property_id": ["123"], "coc_med": [0.12]})
            with patch.dict(sys.modules, {"coc_scorecard": fake}):
                result = str_fit._load_coc_scores(
                    pd.DataFrame({"property_id": [123, 456]}),
                    {"shortlist": {"coc_assumptions_path": str(path)}})
            self.assertEqual(len(result), 2)
            self.assertEqual(result.iloc[0]["coc_med"], 0.12)
            self.assertTrue(pd.isna(result.iloc[1]["coc_med"]))

    def test_disabled_pool_enrichment_not_marked_attempted(self):
        data = pd.DataFrame({"property_id": ["123"]})
        result = str_fit._attach_pool_enrichment_status(data, data, pd.DataFrame(), attempted=False)
        self.assertFalse(bool(result.iloc[0]["pool_enrichment_attempted"]))
        self.assertEqual(result.iloc[0]["pool_enrichment_result"], "not_attempted")

    def test_html_is_unknown_by_default_and_rechecks_relative_age(self):
        html = coc_dashboard.render_dashboard_html({"data_freshness": reliability.freshness(
            good_report(), reliability.timestamp("2026-12-29T08:00:00-08:00"))})
        self.assertIn("Data freshness unknown", html)
        self.assertIn("STALE — Historical listings only.", html)
        self.assertIn("48 * 60 * 60 * 1000", html)
        self.assertIn("No current listing count verified.", html)

    def test_workflow_always_reports_without_issues_dependency(self):
        wf = yaml.safe_load((ROOT / ".github/workflows/daily_incremental_scrape.yml").read_text())
        self.assertNotIn("issues", wf["permissions"])
        steps = wf["jobs"]["incremental-scrape"]["steps"]
        for token in ("Publish current-run status", "Upload incremental health", "Alert or heartbeat"):
            self.assertEqual(next(s for s in steps if token in s["name"])["if"], "always()")


if __name__ == "__main__":
    unittest.main()
