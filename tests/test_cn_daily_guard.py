import pytest

from scripts import run_daily as rd


def test_conflicting_close_and_target_session():
    bars = [{"ts": "2026-12-10T16:00:00Z", "close": .81}]
    final = [{"ts": "2026-12-11T07:00:00Z", "close": .807}]
    assert rd._check_cn_closes(bars, final, "2026-12-11") == "CN_CLOSE_MISMATCH"
    assert rd._check_cn_closes(bars, final, "2026-12-12") == "MISSING_TARGET_DATE_BAR"
    assert rd._check_cn_closes(bars, final, "2026-12-10") == "MISSING_TARGET_DATE_BAR"
    assert rd._check_cn_closes(bars, final + [{"ts": "2026-12-11T07:00:00Z", "close": .81}],
                               "2026-12-11") == "CN_CLOSE_CONFLICT"


def test_rounding_and_wrong_minutes():
    bars = [{"ts": "2026-12-11T01:30:00Z", "close": .40200001001}]
    previous = {"ts": "2026-12-10T07:00:00Z", "close": .409}
    assert rd._check_cn_closes(bars + [previous], [{"ts": "2026-12-11T07:00:00Z", "close": .402}, previous],
                               "2026-12-11") is None
    for ts in ["2026-12-11T06:55:00Z", "2026-12-10T07:00:00Z", "bad"]:
        assert rd._check_cn_closes(bars, [{"ts": ts, "close": .402}], "2026-12-11") == "CN_CLOSE_UNCONFIRMED"


@pytest.mark.parametrize("price", [None, -1, float("nan"), 0, "bad"])
def test_invalid_close_is_not_confirmation(price):
    bars = [{"ts": "2026-12-11T01:30:00Z", "close": .402}]
    assert rd._check_cn_closes(bars, [{"ts": "2026-12-11T07:00:00Z", "close": price}],
                               "2026-12-11") == "CN_CLOSE_UNCONFIRMED"


def test_no_model_or_write_when_conflicting(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGES_URL", "https://test.invalid")
    monkeypatch.setattr(rd, "_load_workbench_daily", lambda *a: {
        "bars": [{"ts": "2026-12-10T16:00:00Z", "open": .810, "high": .815, "low": .800, "close": .810, "volume": 100}],
        "sources": [{"source": "test"}], "indicators": {},
    })
    monkeypatch.setattr(rd, "_load_workbench_news", lambda *a: {"items": [], "sources": []})
    monkeypatch.setattr(rd, "_closing_rows", lambda *a: [{"ts": "2026-12-11T07:00:00Z", "close": .807}])
    monkeypatch.setattr(rd, "publish_evidence_bundle", lambda *a, **kw: pytest.fail("unexpected publish"))
    out = rd.run_ticker("512480.SS", "2026-12-11", ["market"], tmp_path)
    assert out["analysis_status"] == "data_validation_failed"
    assert "CN_CLOSE_MISMATCH" in out["error"]
    assert not out["report"] and out["rating"] is None



def test_next_local_session_and_indicators_are_not_replayed(monkeypatch):
    monkeypatch.setenv("PAGES_URL", "https://test.invalid")
    monkeypatch.setattr(rd, "_workflow_identity", lambda: {"scope": "legacy"})

    class Data:
        status_code = 200

        def json(self):
            return {"status": "ok", "indicators": {"future": 999}, "data": [
                {"ts": "2026-12-10T16:00:00Z", "close": 999},
                {"ts": "2026-12-09T16:00:00Z", "close": 1},
            ]}

    monkeypatch.setattr("requests.get", lambda *a, **kw: Data())
    out = rd._load_workbench_daily("512480.SS", "2026-12-10")
    assert [b["close"] for b in out["bars"]] == [1]
    assert "future" not in out["indicators"]


def test_previous_trading_close_used_for_daily_return():
    bars = [{"ts": "2026-12-11T01:30:00Z", "close": .402}, {"ts": "2026-12-09T16:00:00Z", "close": .410}]
    minutes = [{"ts": "2026-12-11T07:00:00Z", "close": .402}, {"ts": "2026-12-10T07:00:00Z", "close": .409}]
    assert rd._check_cn_closes(bars, minutes, "2026-12-11") == "CN_PREVIOUS_CLOSE_MISMATCH"
    bars[1]["close"] = .409
    assert rd._check_cn_closes(bars, minutes, "2026-12-11") is None


def test_double_confirmation_needs_two_sessions():
    rows = [{"ts": "2026-12-11T07:00:00Z", "close": .402}]
    assert rd._check_cn_closes(rows, rows, "2026-12-11") == "CN_PREVIOUS_CLOSE_UNCONFIRMED"


def test_direct_rebuild_uses_complete_series_and_local_cutoff(monkeypatch):
    from datetime import date, timedelta

    monkeypatch.setenv("TRADINGAGENTS_CN_ETF_DIRECT", "1")
    monkeypatch.setattr(rd, "_load_workbench_daily", lambda *a: pytest.fail("mixed providers"))
    monkeypatch.setattr(rd, "_load_workbench_news", lambda *a: {
        "items": [{"publishedAt": "2026-12-11T08:01:00Z", "title": "after cutoff"}],
        "sources": [],
    })
    day = date(2026, 12, 11)
    dates = [day - timedelta(days=i) for i in range(320)]
    rows = [[d.isoformat(), ".809", ".807", ".812", ".792", "123"] for d in reversed(dates) if d.weekday() < 5]

    class Response:
        status_code = 200

        def json(self):
            return {"code": 0, "data": {"sh512480": {"qfqday": rows}}}

    requests_sent = []

    def capture_request(url, *, params, timeout):
        requests_sent.append(params["param"])
        return Response()

    monkeypatch.setattr("requests.get", capture_request)
    out = rd.build_runtime_evidence("512480.SS", "2026-12-11")
    assert requests_sent == [f"sh512480,day,,{day.isoformat()},640,qfq"]
    assert out["canRate"] and out["bars"][-1]["close"] == .807
    assert out["indicators"]["ma200"] == .807
    assert out["asOf"] == "2026-12-11T08:00:00Z" and not out["news"]
    assert out["sources"][0]["source"] == "tencent-qfq-direct"
    assert rd._direct_cn_daily("512480.SS", "2026-12-10") is None
    rows[-2] = rows[-1]
    assert rd._direct_cn_daily("512480.SS", "2026-12-11") is None
    assert rd.build_runtime_evidence("512480.SS", "2026-12-11")["canRate"] is False
