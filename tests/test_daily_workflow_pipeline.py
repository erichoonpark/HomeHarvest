from pathlib import Path
import yaml


def _workflow():
    path = Path(__file__).resolve().parents[1] / ".github/workflows/daily_incremental_scrape.yml"
    return path.read_text(), yaml.safe_load(path.read_text())


def test_daily_workflow_runs_full_pipeline_and_tracks_outputs():
    text, workflow = _workflow()
    steps = workflow["jobs"]["incremental-scrape"]["steps"]
    names = [step["name"] for step in steps]
    assert "examples/daily_str_pipeline.py" in text
    assert "--mode incremental" in text
    assert "--last-success-report" in text
    assert "HOMEHARVEST_APPROVED_LEGACY_SOURCE" in text
    assert "issues: write" not in text
    assert "github.rest.issues" not in text
    assert "max_attempts" not in text
    assert "git rebase" not in text
    assert names.index("Validate and stage successful candidate") < names.index("Commit and push verified updates to master")
    for name in ("Publish current-run status independently of GitHub Issues",
                 "Upload incremental health report",
                 "Alert or heartbeat through approved independent receiver"):
        assert next(s for s in steps if s["name"] == name)["if"] == "always()"
    assert "HOMEHARVEST_ALERT_WEBHOOK" in text
    for filename in ("combined.csv", "combined.xlsx", "str_suitability_filter.xlsx",
                     "coc_scorecard.xlsx", "coc_dashboard.html", "incremental_health_report.json"):
        assert f"examples/zips/{filename}" in text


def test_daily_workflow_has_one_daily_cron_schedule():
    _, workflow = _workflow()
    on_block = workflow.get("on") or workflow.get(True)
    assert on_block["schedule"] == [{"cron": "10 13 * * *"}]
