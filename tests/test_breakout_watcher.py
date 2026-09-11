import json
from datetime import datetime, timezone

from egx.breakout.breakout_watcher import evaluate_once, live_phase_context, load_watchlist, main


def _write_watchlist(path):
    path.write_text(
        json.dumps(
            {
                "date": "2026-05-13",
                "candidates": [
                    {
                        "symbol": "ASPI",
                        "entry": 10.0,
                        "scale1": 10.0,
                        "t1": 10.3,
                        "sl": 9.85,
                        "avg_volume_20d": 50000,
                        "signal_labels": ["ADX", "EMA"],
                    },
                    {
                        "symbol": "COMI",
                        "entry": 20.0,
                        "scale1": 20.1,
                        "t1": 20.5,
                        "sl": 19.8,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )


def test_watcher_one_shot_dry_run_writes_decisions(tmp_path):
    watchlist = tmp_path / "watchlist.json"
    quotes = tmp_path / "quotes.json"
    out = tmp_path / "state.jsonl"
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    _write_watchlist(watchlist)
    quotes.write_text(
        json.dumps(
            {
                "quotes": [
                    {
                        "symbol": "ASPI",
                        "price": 10.0,
                        "volume": 100000,
                        "quote_time": now.isoformat(),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    decisions = evaluate_once("2026-05-13", watchlist, quotes, out, now=now, dry_run=True)

    assert decisions[0]["symbol"] == "ASPI"
    assert decisions[0]["outcome"] == "BREAKOUT_CONFIRMED"
    assert decisions[0]["volume_ratio"] == 2.0
    assert decisions[0]["volume_status"] == "known_confirmed"
    assert decisions[0]["dry_run"] is True
    assert out.read_text(encoding="utf-8").count("\n") == 2


def test_watcher_records_missing_quote(tmp_path):
    watchlist = tmp_path / "watchlist.json"
    quotes = tmp_path / "quotes.json"
    out = tmp_path / "state.jsonl"
    _write_watchlist(watchlist)
    quotes.write_text(json.dumps({"quotes": []}), encoding="utf-8")

    decisions = evaluate_once("2026-05-13", watchlist, quotes, out, dry_run=True)

    assert {d["outcome"] for d in decisions} == {"MISSING_QUOTE"}


def test_watcher_suppresses_duplicate_symbol_outcome(tmp_path):
    watchlist = tmp_path / "watchlist.json"
    quotes = tmp_path / "quotes.json"
    out = tmp_path / "state.jsonl"
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    _write_watchlist(watchlist)
    quotes.write_text(
        json.dumps(
            {
                "quotes": [
                    {"symbol": "ASPI", "price": 10.0, "quote_time": now.isoformat()},
                    {"symbol": "COMI", "price": 20.1, "quote_time": now.isoformat()},
                ]
            }
        ),
        encoding="utf-8",
    )

    first = evaluate_once("2026-05-13", watchlist, quotes, out, now=now, dry_run=True)
    second = evaluate_once("2026-05-13", watchlist, quotes, out, now=now, dry_run=True)

    assert any(d["suppressed"] is False for d in first)
    assert all(d["suppressed"] is True for d in second)


def test_watcher_tracks_t1_t2_sl_and_profit_drawdown(tmp_path):
    watchlist = tmp_path / "watchlist.json"
    quotes = tmp_path / "quotes.json"
    out = tmp_path / "state.jsonl"
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    watchlist.write_text(
        json.dumps(
            {
                "date": "2026-05-13",
                "candidates": [
                    {"symbol": "ASPI", "entry": 10.0, "scale1": 10.0, "t1": 10.3, "t2": 10.6, "sl": 9.85}
                ],
            }
        ),
        encoding="utf-8",
    )

    for price in (10.0, 10.35, 10.7, 9.8):
        quotes.write_text(
            json.dumps({"quotes": [{"symbol": "ASPI", "price": price, "quote_time": now.isoformat()}]}),
            encoding="utf-8",
        )
        evaluate_once("2026-05-13", watchlist, quotes, out, now=now, dry_run=True)

    records = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    final = records[-1]

    assert final["outcome"] == "SL_HIT"
    assert final["hit_T1"] is True
    assert final["hit_T2"] is True
    assert final["hit_SL"] is True
    assert final["max_profit_pct"] == 7.0
    assert final["max_drawdown_pct"] == -2.0
    assert final["resolved_at"] is not None
    assert final["final_status"] == "SL_HIT"


def test_watcher_flags_false_breakout_after_confirmation_reversal(tmp_path):
    watchlist = tmp_path / "watchlist.json"
    quotes = tmp_path / "quotes.json"
    out = tmp_path / "state.jsonl"
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    watchlist.write_text(
        json.dumps(
            {
                "date": "2026-05-13",
                "candidates": [
                    {
                        "symbol": "ASPI",
                        "entry": 10.0,
                        "scale1": 10.0,
                        "t1": 10.3,
                        "sl": 9.85,
                        "score_pre": 10.0,
                        "signal_labels": ["ADX", "EMA", "RSI", "MACD", "VOL", "TREND", "MOM", "SETUP"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    quotes.write_text(
        json.dumps({"quotes": [{"symbol": "ASPI", "price": 10.0, "volume": 100000, "quote_time": now.isoformat()}]}),
        encoding="utf-8",
    )
    evaluate_once("2026-05-13", watchlist, quotes, out, now=now, dry_run=True)
    quotes.write_text(
        json.dumps({"quotes": [{"symbol": "ASPI", "price": 9.95, "quote_time": now.isoformat()}]}),
        encoding="utf-8",
    )
    decisions = evaluate_once("2026-05-13", watchlist, quotes, out, now=now, dry_run=True)

    assert decisions[0]["outcome"] == "BREAKOUT_FAILED"
    assert decisions[0]["false_breakout"] is True
    assert decisions[0]["final_status"] == "BREAKOUT_FAILED"


def test_load_watchlist_accepts_realish_picks_dict_and_price_derived_levels(tmp_path):
    watchlist = tmp_path / "watchlist.json"
    watchlist.write_text(
        json.dumps(
            {
                "picks": [
                    {
                        "ticker": "aspi",
                        "last": 10.0,
                        "score_pre": 8.5,
                        "signal_labels": ["ADX", "EMA"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    candidates = load_watchlist(watchlist)

    assert candidates[0].symbol == "ASPI"
    assert candidates[0].entry == 10.0
    assert candidates[0].sl < candidates[0].entry < candidates[0].t1


def test_list_of_symbols_is_supported_and_skipped_with_reason(tmp_path):
    watchlist = tmp_path / "watchlist.json"
    quotes = tmp_path / "quotes.json"
    out = tmp_path / "state.jsonl"
    report = tmp_path / "report.json"
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    watchlist.write_text(json.dumps(["ASPI", "COMI"]), encoding="utf-8")
    quotes.write_text(json.dumps({"quotes": []}), encoding="utf-8")

    decisions = evaluate_once(
        "2026-05-13",
        watchlist,
        quotes,
        out,
        now=now,
        dry_run=True,
        report_out=report,
    )
    payload = json.loads(report.read_text(encoding="utf-8"))

    assert decisions == []
    assert payload["watchlist_count"] == 2
    assert payload["skipped_count"] == 2
    assert payload["skipped_reasons"][0]["status"] == "SKIPPED_INVALID_CANDIDATE"
    assert payload["skipped_reasons"][0]["reason"] == "missing entry price"


def test_watcher_writes_dry_run_report_with_counts(tmp_path):
    watchlist = tmp_path / "watchlist.json"
    quotes = tmp_path / "quotes.json"
    out = tmp_path / "state.jsonl"
    report = tmp_path / "dry_run_report_2026-05-13.json"
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    _write_watchlist(watchlist)
    quotes.write_text(
        json.dumps(
            {
                "quotes": [
                    {"symbol": "ASPI", "price": 10.0, "volume": 100000, "quote_time": now.isoformat()},
                    {"symbol": "COMI", "price": 22.0, "volume": 100000, "quote_time": now.isoformat()},
                ]
            }
        ),
        encoding="utf-8",
    )

    evaluate_once("2026-05-13", watchlist, quotes, out, now=now, dry_run=True, report_out=report)

    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["run_date"] == "2026-05-13"
    assert payload["watchlist_count"] == 2
    assert payload["quotes_count"] == 2
    assert payload["evaluated_count"] == 2
    assert payload["alert_counts"]["BREAKOUT_CONFIRMED"] == 1
    assert payload["alert_counts"]["DO_NOT_CHASE"] == 1
    assert payload["volume_status_counts"]["known_confirmed"] == 1
    assert payload["top_candidates"][0]["volume_status"] == "known_confirmed"
    assert payload["top_candidates"][0]["macro_support_source"] == "default_neutral"
    assert payload["macro_support_source_counts"]["default_neutral"] == 2
    assert payload["quote_cache_path"] == str(quotes)
    assert payload["quotes_loaded_count"] == 2
    assert payload["missing_count"] == 0
    assert payload["schema_detected"] == "quotes"
    assert payload["top_candidates"][0]["symbol"] == "ASPI"


def test_watcher_skips_invalid_derived_levels_and_continues(tmp_path):
    watchlist = tmp_path / "watchlist.json"
    quotes = tmp_path / "quotes.json"
    out = tmp_path / "state.jsonl"
    report = tmp_path / "report.json"
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    watchlist.write_text(
        json.dumps(
            {
                "candidates": [
                    {"symbol": "BAD", "entry": 10.0, "scale1": 9.0, "t1": 10.5, "sl": 9.8},
                    {"symbol": "ASPI", "entry": 10.0, "scale1": 10.0, "t1": 10.3, "sl": 9.85},
                ]
            }
        ),
        encoding="utf-8",
    )
    quotes.write_text(
        json.dumps(
            {
                "quotes": [
                    {"symbol": "BAD", "price": 10.2, "quote_time": now.isoformat()},
                    {"symbol": "ASPI", "price": 10.0, "quote_time": now.isoformat()},
                ]
            }
        ),
        encoding="utf-8",
    )

    decisions = evaluate_once("2026-05-13", watchlist, quotes, out, now=now, dry_run=True, report_out=report)
    payload = json.loads(report.read_text(encoding="utf-8"))

    assert [decision["symbol"] for decision in decisions] == ["ASPI"]
    assert payload["evaluated_count"] == 1
    assert payload["skipped_count"] == 1
    assert payload["skipped_reasons"] == [
        {
            "symbol": "BAD",
            "status": "SKIPPED_INVALID_LEVELS",
            "reason": "levels must satisfy SL < entry < T1",
            "candidate": {"entry": 10.0, "t1": 10.5, "sl": 9.8, "scale1": 9.0},
        }
    ]


def test_cli_one_shot_writes_report_path(tmp_path, capsys):
    watchlist = tmp_path / "watchlist.json"
    quotes = tmp_path / "quotes.json"
    out = tmp_path / "state.jsonl"
    report = tmp_path / "report.json"
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    _write_watchlist(watchlist)
    quotes.write_text(
        json.dumps({"quotes": [{"symbol": "ASPI", "price": 10.0, "quote_time": now.isoformat()}]}),
        encoding="utf-8",
    )

    status = main(
        [
            "--date",
            "2026-05-13",
            "--dry-run",
            "--once",
            "--watchlist",
            str(watchlist),
            "--quotes",
            str(quotes),
            "--out",
            str(out),
            "--report-out",
            str(report),
            "--max-candidates",
            "2",
            "--min-score",
            "65",
        ]
    )

    assert status == 0
    assert json.loads(report.read_text(encoding="utf-8"))["run_date"] == "2026-05-13"
    assert json.loads(capsys.readouterr().out)["report_out"] == str(report)


def test_positive_volume_without_history_is_unknown_not_fabricated_confirmation(tmp_path):
    watchlist = tmp_path / "watchlist.json"
    quotes = tmp_path / "quotes.json"
    out = tmp_path / "state.jsonl"
    report = tmp_path / "report.json"
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    watchlist.write_text(
        json.dumps(
            {
                "candidates": [
                    {
                        "symbol": "ASPI",
                        "entry": 10.0,
                        "scale1": 10.0,
                        "t1": 10.3,
                        "sl": 9.85,
                        "signal_labels": ["ADX", "EMA"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    quotes.write_text(
        json.dumps({"quotes": [{"symbol": "ASPI", "price": 10.0, "volume": 100000, "quote_time": now.isoformat()}]}),
        encoding="utf-8",
    )

    decisions = evaluate_once("2026-05-13", watchlist, quotes, out, now=now, dry_run=True, report_out=report)
    payload = json.loads(report.read_text(encoding="utf-8"))

    assert decisions[0]["volume_ratio"] is None
    assert decisions[0]["volume_status"] == "unknown_history"
    assert decisions[0]["macro_support_source"] == "default_neutral"
    assert decisions[0]["relative_strength_source"] == "signals_or_pre_score"
    assert decisions[0]["outcome"] == "PRE_BREAKOUT_WATCH"
    assert payload["volume_status_counts"]["unknown_history"] == 1


def test_live_phase_classifies_opening_and_discovery_windows():
    opening = datetime(2026, 5, 13, 7, 5, tzinfo=timezone.utc)
    discovery = datetime(2026, 5, 13, 7, 50, tzinfo=timezone.utc)

    assert live_phase_context(opening)["live_phase"] == "OPENING_NOISE"
    assert live_phase_context(opening)["minutes_since_open"] == 5
    assert live_phase_context(discovery)["live_phase"] == "BREAKOUT_DISCOVERY"


def test_opening_noise_demotes_confirmation_without_sector_support(tmp_path):
    watchlist = tmp_path / "watchlist.json"
    quotes = tmp_path / "quotes.json"
    out = tmp_path / "state.jsonl"
    report = tmp_path / "report.json"
    now = datetime(2026, 5, 13, 7, 5, tzinfo=timezone.utc)
    watchlist.write_text(
        json.dumps(
            {
                "candidates": [
                    {
                        "symbol": "ASPI",
                        "sector": "Industrial",
                        "entry": 10.0,
                        "scale1": 10.0,
                        "t1": 10.3,
                        "sl": 9.85,
                        "avg_volume_20d": 50000,
                        "score_pre": 10.0,
                        "signal_labels": ["ADX", "EMA", "RSI", "MACD", "VOL", "TREND", "MOM", "SETUP"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    quotes.write_text(
        json.dumps({"quotes": [{"symbol": "ASPI", "price": 10.0, "volume": 100000, "quote_time": now.isoformat()}]}),
        encoding="utf-8",
    )

    decisions = evaluate_once("2026-05-13", watchlist, quotes, out, now=now, dry_run=True, report_out=report)
    payload = json.loads(report.read_text(encoding="utf-8"))

    assert decisions[0]["base_outcome"] == "BREAKOUT_CONFIRMED"
    assert decisions[0]["outcome"] == "PRE_BREAKOUT_WATCH"
    assert "opening_noise_demoted_confirmed" in decisions[0]["reason_codes"]
    assert payload["live_phase_counts"]["OPENING_NOISE"] == 1


def test_sector_context_marks_leader_and_report_summary(tmp_path):
    watchlist = tmp_path / "watchlist.json"
    quotes = tmp_path / "quotes.json"
    out = tmp_path / "state.jsonl"
    report = tmp_path / "report.json"
    now = datetime(2026, 5, 13, 7, 50, tzinfo=timezone.utc)
    watchlist.write_text(
        json.dumps(
            {
                "candidates": [
                    {
                        "symbol": "LEAD",
                        "sector": "Banks",
                        "entry": 10.0,
                        "scale1": 10.0,
                        "t1": 10.3,
                        "sl": 9.85,
                        "avg_volume_20d": 50000,
                        "score_pre": 9.0,
                        "signal_labels": ["ADX", "EMA", "RSI", "MACD", "VOL"],
                    },
                    {
                        "symbol": "PEER",
                        "sector": "Banks",
                        "entry": 20.0,
                        "scale1": 20.0,
                        "t1": 20.6,
                        "sl": 19.7,
                        "avg_volume_20d": 50000,
                        "score_pre": 8.0,
                        "signal_labels": ["ADX", "EMA"],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    quotes.write_text(
        json.dumps(
            {
                "quotes": [
                    {"symbol": "LEAD", "price": 10.0, "volume": 100000, "quote_time": now.isoformat()},
                    {"symbol": "PEER", "price": 20.0, "volume": 80000, "quote_time": now.isoformat()},
                ]
            }
        ),
        encoding="utf-8",
    )

    decisions = evaluate_once("2026-05-13", watchlist, quotes, out, now=now, dry_run=True, report_out=report)
    payload = json.loads(report.read_text(encoding="utf-8"))
    lead = next(item for item in decisions if item["symbol"] == "LEAD")

    assert lead["sector"] == "BANKS"
    assert lead["is_sector_leader"] is True
    assert lead["sector_trend_status"] in {"MILD_UP", "STRONG_UP"}
    assert payload["sector_trend_summary"]["BANKS"]["leaders"] == ["LEAD"]
    assert payload["unknown_indicator_counts"]["vwap"] == 2


def test_orb_and_vwap_are_computed_from_persisted_snapshots(tmp_path):
    watchlist = tmp_path / "watchlist.json"
    quotes = tmp_path / "quotes.json"
    out = tmp_path / "state.jsonl"
    report = tmp_path / "report.json"
    watchlist.write_text(
        json.dumps(
            {
                "candidates": [
                    {
                        "symbol": "ASPI",
                        "sector": "Industrial",
                        "entry": 10.0,
                        "scale1": 10.0,
                        "t1": 10.3,
                        "sl": 9.85,
                        "avg_volume_20d": 50000,
                        "score_pre": 9.0,
                        "signal_labels": ["ADX", "EMA", "VOL"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    for minute, price, volume in ((1, 10.00, 1000), (8, 10.05, 2200), (16, 10.12, 4000)):
        now = datetime(2026, 5, 13, 7, minute, tzinfo=timezone.utc)
        quotes.write_text(
            json.dumps(
                {
                    "quotes": [
                        {
                            "symbol": "ASPI",
                            "price": price,
                            "volume": volume,
                            "quote_time": now.isoformat(),
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        decisions = evaluate_once("2026-05-13", watchlist, quotes, out, now=now, dry_run=True, report_out=report)

    latest = decisions[0]
    payload = json.loads(report.read_text(encoding="utf-8"))

    assert latest["orb_ready"] is True
    assert latest["orb_high"] == 10.05
    assert latest["orb_position"] == "ABOVE_ORB_HIGH"
    assert latest["orb_breakout_confirmed"] is True
    assert latest["vwap"] is not None
    assert latest["vwap_status"] in {"ABOVE_VWAP", "EXTENDED_ABOVE_VWAP"}
    assert payload["orb_status_counts"]["ABOVE_ORB_HIGH"] == 1
    assert payload["unknown_indicator_counts"]["orb"] == 0
    assert payload["unknown_indicator_counts"]["vwap"] == 0
