import json
import os
from datetime import datetime, timedelta, timezone

from egx.breakout.live_quote_reader import inspect_quote_cache, read_quote_cache


def test_read_quote_cache_parses_symbol_map(tmp_path):
    path = tmp_path / "quotes.json"
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    path.write_text(
        json.dumps(
            {
                "source": "egxbot_api",
                "quotes": {
                    "aspi": {
                        "price": 10.25,
                        "volume": 100000,
                        "quote_time": now.isoformat(),
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    quotes = read_quote_cache(path)

    assert quotes["ASPI"].price == 10.25
    assert quotes["ASPI"].volume == 100000
    assert quotes["ASPI"].source == "egxbot_api"


def test_read_quote_cache_marks_stale_via_live_quote_age(tmp_path):
    path = tmp_path / "quotes.json"
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    quote_time = now - timedelta(seconds=120)
    path.write_text(
        json.dumps(
            {
                "quotes": [
                    {
                        "symbol": "ASPI",
                        "close": 10.25,
                        "timestamp": quote_time.isoformat(),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    quotes = read_quote_cache(path)

    assert quotes["ASPI"].is_stale(now, 90) is True


def test_read_quote_cache_returns_empty_for_missing_file(tmp_path):
    assert read_quote_cache(tmp_path / "missing.json") == {}


def test_read_quote_cache_supports_nested_records_shape(tmp_path):
    path = tmp_path / "quotes.json"
    quote_time = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    path.write_text(
        json.dumps(
            {
                "source": "rubix",
                "records": {
                    "ASPI": {
                        "quote": {
                            "last": 10.4,
                            "vol": 5000,
                            "updated_at": quote_time.isoformat(),
                        }
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    quotes = read_quote_cache(path)

    assert quotes["ASPI"].price == 10.4
    assert quotes["ASPI"].volume == 5000
    assert quotes["ASPI"].source == "rubix"


def test_read_quote_cache_supports_rows_code_current_price_and_numeric_strings(tmp_path):
    path = tmp_path / "rubix_quotes.json"
    quote_time = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    path.write_text(
        json.dumps(
            {
                "source": "rubix",
                "quote_count": "1",
                "last_error": None,
                "data": {
                    "rows": [
                        {
                            "code": "aspi",
                            "current_price": "10.75",
                            "traded_volume": "12345",
                            "last_update": quote_time.isoformat(),
                        }
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    info = inspect_quote_cache(path, now=quote_time)

    assert info.schema_detected == "data.rows"
    assert info.source == "rubix"
    assert info.quote_count == 1
    assert info.last_error is None
    assert info.quotes["ASPI"].price == 10.75
    assert info.quotes["ASPI"].volume == 12345


def test_read_quote_cache_uses_file_mtime_when_timestamp_missing(tmp_path):
    path = tmp_path / "live_quotes.json"
    mtime = datetime(2026, 5, 13, 8, 1, tzinfo=timezone.utc)
    path.write_text(
        json.dumps({"items": [{"ticker": "COMI", "last_price": "20.5", "vol": "7000"}]}),
        encoding="utf-8",
    )
    os.utime(path, (mtime.timestamp(), mtime.timestamp()))

    info = inspect_quote_cache(path, now=mtime + timedelta(seconds=10))

    assert info.schema_detected == "items"
    assert info.mtime == mtime.isoformat()
    assert info.age_seconds == 10.0
    assert info.quotes["COMI"].quote_time == mtime


def test_quote_cache_metadata_reports_health_warnings(tmp_path):
    path = tmp_path / "live_quote_collector_health.json"
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    path.write_text(
        json.dumps({"source": "egxbot_api", "quote_count": 0, "last_error": "timeout"}),
        encoding="utf-8",
    )

    info = inspect_quote_cache(path, now=now)

    assert info.source == "egxbot_api"
    assert info.quotes_loaded_count == 0
    assert "quote cache last_error present" in info.warnings


def test_reader_parses_session_quote_fields(tmp_path):
    path = tmp_path / "rubix_quotes.json"
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    path.write_text(
        json.dumps(
            {
                "source": "egxbot_api_collector",
                "quotes": {
                    "ASPI": {
                        "last": "10.25",
                        "open": "10.00",
                        "high": "10.30",
                        "low": "9.95",
                        "change_pct": "2.5",
                        "volume": "120,000",
                        "timestamp": now.isoformat(),
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    quote = inspect_quote_cache(path, now=now).quotes["ASPI"]

    assert quote.open == 10.0
    assert quote.high == 10.3
    assert quote.low == 9.95
    assert quote.change_pct == 2.5
    assert quote.volume == 120000
