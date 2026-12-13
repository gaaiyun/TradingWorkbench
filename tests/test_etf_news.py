from scripts import run_daily as rd
from tradingagents.etf_news import screen

CUT = "2026-12-11T08:00:00Z"
SYMBOL = "515880.SS"


def item(**fields):
    return dict({
        "symbol": SYMBOL, "title": "通信ETF国泰（515880）分红公告", "source": "上交所",
        "url": "https://www.sse.com.cn/disclosure/a", "sourceTier": "evidence",
        "publishedAt": "2026-12-11T15:58:00+08:00", "fetchedAt": CUT,
    }, **fields)


def bundle(*items):
    return {"status": "ok", "items": list(items)}


def test_only_dated_first_party_on_topic_in_ledger():
    rejected = [
        item(title="中韩半导体ETF资金流入"), item(title="512480 通信设备订单"),
        item(symbol="512480.SS"), item(publishedAt="2026-12-11T16:01:00+08:00"),
        item(fetchedAt="2026-12-11T08:00:01Z"), item(fetchedAt=None),
        item(url="https://www.sse.com.cn.fake.org/"), item(url="javascript:bad"),
        item(publishedAt="2026-12-04T07:59:59Z"), item(publishedAt="2026-12-11"),
        item(publishedAt="bad"), item(sourceTier="discovery"),
    ]
    for row in rejected:
        news, brief = screen(SYMBOL, CUT, bundle(row), bundle())
        assert not news and not brief["stories"], row
    news, brief = screen(SYMBOL, CUT, bundle(item(), item()), bundle())
    assert len(news) == len(brief["stories"]) == 1
    assert brief["stories"][0]["time"] == "12-11 15:58"


def test_discovery_dedup_and_indirect_channel():
    def media(title, n):
        return item(title=title, url=f"https://finance.eastmoney.com/a/{n}",
                    sourceTier="discovery", source="媒体")
    rows = bundle(media("芯片出口限制", 1), media("另一通信ETF发布公告", 2),
                  media("光模块订单增长", 3), media("光模块订单增长！", 4),
                  media("通信ETF国泰（515880）净流入", 5))
    news, brief = screen(SYMBOL, CUT, {"status": "failed", "items": []}, rows)
    assert not news and len(brief["stories"]) == 2
    result = {"ticker": SYMBOL, "rating": "Buy", "analysis_status": "insufficient_evidence",
              "audit_status": "legacy_unverified", "news_brief": brief}
    title, message = rd.build_push_message("2026-12-11", [result], "mock")
    assert "Buy" not in title + message and "未评级" in message
    for s in ["不可用", "待核", "份额", "间接", "订单", "12-11 15:58", "https://finance"]:
        assert s in message
    assert "芯片" not in message


def test_no_false_empty_when_feed_is_down():
    _, brief = screen(SYMBOL, CUT, bundle(), {"status": "failed", "items": []})
    assert brief["evidence"] == "ok" and brief["discovery"] == "failed"
    assert not brief["stories"]


def test_news_sources_cannot_break_links_or_inject_markdown():
    for url in ("https://news.google.com/x", "https://evil@www.sse.com.cn/x",
                "https://www.sse.com.cn/x)[fake](x", "https://[malformed"):
        assert not screen(SYMBOL, CUT, bundle(item(url=url)), bundle())[0]


def test_correct_fund_name_and_old_story_diversity():
    symbol = "512480.SS"
    fund = item(symbol=symbol, title="国联安中证全指半导体产品与设备交易型开放式指数证券投资基金公告")
    wrong = item(symbol=symbol, title="国泰CES半导体芯片行业交易型开放式指数证券投资基金公告")
    assert not screen(symbol, CUT, bundle(wrong), bundle())[0]
    assert len(screen(symbol, CUT, bundle(fund), bundle())[0]) == 1
    rows = [
        item(title="515880 " + title, sourceTier="discovery", publishedAt="2026-12-09T07:59:00Z",
             url=f"https://stock.eastmoney.com/a/{n}")
        for n, title in enumerate(["净流入", "吸金", "分红公告"])
    ]
    _, brief = screen(SYMBOL, CUT, bundle(), bundle(*rows))
    assert [s["title"] for s in brief["stories"]] == ["515880 净流入", "515880 分红公告"]
    assert brief["stories"][0]["age_hours"] == 48


def test_direct_packet_only_cites_official_rows(monkeypatch):
    calls = []
    monkeypatch.setenv("TRADINGAGENTS_CN_ETF_DIRECT", "1")
    monkeypatch.setenv("PAGES_URL", "https://site.test/")
    monkeypatch.setattr(rd, "_direct_cn_daily", lambda *a: {
        "bars": [], "indicators": {}, "sources": [{"source": "prices"}],
    })

    def response(url, params, **kwargs):
        calls.append(params)
        official = params["tier"] == "evidence"
        row = item(fetchedAt="2026-12-12T09:00:00Z", version_seen_at=CUT) if official else item(
            title="光模块订单", sourceTier="discovery", url="https://finance.eastmoney.com/a/1")

        class Data:
            status_code = 200

            def json(self):
                return {"status": "ok", "data": [row], "sources": [{"source": "future"}]}

        return Data()

    monkeypatch.setattr("requests.get", response)
    brief = {}
    packet = rd.build_runtime_evidence(SYMBOL, "2026-12-11", news_brief=brief)
    assert len(packet["news"]) == 1 and packet["news"][0]["sourceTier"] == "evidence"
    assert len(brief["stories"]) == 2
    assert not any(s["source"] == "future" for s in packet["sources"])
    assert all(x["to"] == CUT for x in calls)
    assert calls[1]["from"] == "2026-12-04T16:00:00+08:00"


def test_current_industry_change_before_old_fund_commentary():
    old = item(publishedAt="2026-12-08T08:00:00Z")
    now = item(title="光模块订单增长", sourceTier="discovery", url="https://stock.eastmoney.com/a/1")
    news, brief = screen(SYMBOL, CUT, bundle(old), bundle(now))
    assert brief["stories"][0]["title"] == now["title"]
    assert [n["title"] for n in news] == [old["title"]]
