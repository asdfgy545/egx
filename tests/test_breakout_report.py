import json
from datetime import datetime, timezone

from egx.breakout.breakout_report import build_report, write_report


def test_build_report_summarizes_alerts_and_omits_secret_like_fields():
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    decisions = [
        {"symbol": "ASPI", "outcome": "BREAKOUT_CONFIRMED", "score": 91.0, "token": "do-not-copy"},
        {
            "symbol": "COMI",
            "outcome": "PRE_BREAKOUT_WATCH",
            "score": 72.0,
            "api_key": "do-not-copy",
            "live_phase": "BREAKOUT_DISCOVERY",
            "sector": "BANKS",
            "sector_trend_status": "STRONG_UP",
            "is_sector_leader": True,
            "vwap_status": "UNKNOWN",
        },
        {"symbol": "EFIH", "outcome": "DO_NOT_CHASE", "score": 0.0},
        {"symbol": "BIOC", "outcome": "BLOCKED_STALE_QUOTE", "score": 0.0},
    ]
    skipped = [{"symbol": "ORWE", "reason": "missing price fields"}]

    report = build_report(
        run_date="2026-05-13",
        generated_at=now,
        watchlist_count=5,
        quotes_count=4,
        decisions=decisions,
        skipped=skipped,
        min_score=65,
        quote_cache={
            "path": "alpha_egx_v8/data/live_quotes.json",
            "source": "egxbot_api",
            "mtime": "2026-05-13T08:00:00+00:00",
            "age_seconds": 12.0,
            "quotes_loaded_count": 4,
            "schema_detected": "quotes",
            "warnings": [],
        },
    )

    assert report["alert_counts"] == {
        "BREAKOUT_CONFIRMED": 1,
        "PRE_BREAKOUT_WATCH": 1,
        "DO_NOT_CHASE": 1,
        "BLOCKED_STALE_QUOTE": 1,
    }
    assert report["top_BREAKOUT_CONFIRMED"][0]["symbol"] == "ASPI"
    assert report["top_PRE_BREAKOUT_WATCH"][0]["symbol"] == "COMI"
    assert report["DO_NOT_CHASE_symbols"] == ["EFIH"]
    assert report["stale_quote_symbols"] == ["BIOC"]
    assert report["missing_count"] == 0
    assert report["stale_count"] == 1
    assert report["volume_status_counts"] == {"unavailable": 4}
    assert report["macro_support_source_counts"] == {"unavailable": 4}
    assert report["live_phase_counts"]["BREAKOUT_DISCOVERY"] == 1
    assert report["sector_trend_summary"]["BANKS"]["leaders"] == ["COMI"]
    assert report["sector_leaders"][0]["symbol"] == "COMI"
    assert report["vwap_status_counts"]["UNKNOWN"] == 4
    assert report["unknown_indicator_counts"]["vwap"] == 4
    assert report["quote_cache_path"] == "alpha_egx_v8/data/live_quotes.json"
    assert report["schema_detected"] == "quotes"
    assert report["top_candidates"][0]["symbol"] == "ASPI"
    rendered = json.dumps(report)
    assert "do-not-copy" not in rendered
    assert "api_key" not in rendered
    assert "token" not in rendered


def test_build_report_warns_when_watchlist_date_is_stale():
    report = build_report(
        run_date="2026-05-12",
        generated_at="2026-05-14T08:00:00+00:00",
        watchlist_count=1,
        quotes_count=1,
        decisions=[],
        skipped=[],
    )

    assert "stale watchlist date: run_date=2026-05-12 generated_date=2026-05-14" in report["warnings"]


def test_write_report_creates_json_file(tmp_path):
    path = tmp_path / "dry_run_report_2026-05-13.json"

    write_report(path, {"run_date": "2026-05-13", "generated_at": "2026-05-13T08:00:00+00:00"})

    assert json.loads(path.read_text(encoding="utf-8"))["run_date"] == "2026-05-13"
