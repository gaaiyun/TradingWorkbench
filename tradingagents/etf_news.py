"""两只境内 ETF 的短期公告与媒体线索分流。媒体不进入模型证据。"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

CST = timezone(timedelta(hours=8))
SECTORS = {
    "515880.SS": ("国泰中证全指通信设备交易型开放式指数", r"光模块|光通信|通信设备|光纤|光缆|运营商集采"),
    "512480.SS": ("国联安中证全指半导体产品与设备交易型开放式指数", r"半导体|集成电路|光刻机|晶圆|芯片|存储器"),
}
EVENT = re.compile("订单|采购|集采|中标|出口|制裁|关税|管制|监管|禁令|条例|细则|产能|扩产|减产|量产|供货|涨价|降价|资本开支|数据中心建设")
EXCLUDE = re.compile("布局机会|值得买|抄底|论坛|博览会|研讨会|展览|产教|招聘|传闻|据传|辟谣|传言")
LABEL = {"ok": "正常", "stale": "更新滞后", "degraded": "覆盖不全", "failed": "不可用"}


def _stamp(value):
    try:
        ts = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return ts.astimezone(CST) if ts.tzinfo else None
    except (ValueError, OverflowError):
        return None


def _safe_url(url, official):
    if not isinstance(url, str) or re.search(r"[\s\x00-\x1f\\<>()\[\]'\"]", url):
        return False
    try:
        parts = urlsplit(url)
        allowed = ("sse.com.cn", "gov.cn") if official else ("finance.eastmoney.com", "stock.eastmoney.com",
                                                            "forex.eastmoney.com", "fund.eastmoney.com")
        return (parts.scheme == "https" and parts.path not in {"", "/"}
                and any(parts.netloc == site or parts.netloc.endswith("." + site) for site in allowed)
                and "@" not in parts.netloc and ":" not in parts.netloc)
    except ValueError:
        return False


def _scope(symbol, title):
    name, sector = SECTORS[symbol]
    if EXCLUDE.search(title):
        return None
    if re.search(rf"(?<!\d){symbol[:6]}(?!\d)", title) or name in title:
        return "本基金"
    if re.search(r"ETF|基金|交易型开放式|(?<!\d)[15]\d{5}(?!\d)", title, re.I):
        return None
    if re.search(sector, title) and EVENT.search(title):
        return "行业间接"
    return None


def _check_next(symbol, title, scope):
    if scope == "本基金":
        if re.search("流入|流出|申购|赎回|资金|吸金", title):
            return "核对份额与净值变化，区分申赎和价格变动"
        if "分红" in title or "拆分" in title:
            return "核对权益登记日、除权日和净值调整"
        return "查基金公告原文、实施时间及持仓变化"
    if re.search("出口|管制|关税|制裁|禁令", title):
        return "查政策适用产品及成份股海外收入敞口"
    if symbol == "515880.SS":
        return "核对设备采购、光模块订单和成份股权重"
    return "核对芯片售价、产能利用率和成份股权重"


def screen(symbol, cutoff, evidence, discovery):
    limit = _stamp(cutoff)
    brief = {"asOf": limit.strftime("%Y-%m-%d %H:%M"), "stories": [], "counts": {}}
    eligible = []
    for tier, feed in (("evidence", evidence), ("discovery", discovery)):
        official = tier == "evidence"
        status = feed.get("status")
        brief[tier] = status if status in LABEL else "failed"
        counts = {"received": len(feed["items"]), "unavailable": 0, "old": 0,
                  "excluded": 0, "duplicate": 0, "kept": 0}
        brief["counts"][tier] = counts
        for row in feed["items"]:
            stamp, seen = _stamp(row.get("publishedAt")), _stamp(row.get("fetchedAt"))
            if not stamp or not seen or not stamp <= seen <= limit:
                counts["unavailable"] += 1
                continue
            if stamp < limit - timedelta(days=7):
                counts["old"] += 1
                continue
            title = " ".join(str(row.get("title") or "").split())
            source = str(row.get("publisher") or row.get("source") or "").strip()
            scope = _scope(symbol, title)
            if (not scope or not source or row.get("symbol") != symbol
                    or row.get("sourceTier") != tier or not _safe_url(row.get("url"), official)
                    or re.search(r"[\x00-\x1f<>\[\]{}\x60\\*_|\u202a-\u202e]", title + source)
                    or len(title) > 160 or len(source) > 50):
                counts["excluded"] += 1
                continue
            eligible.append((tier, scope, stamp, row, title, source))

    news, seen_keys, shown, digest = [], set(), set(), []
    # 同一条优先保留官方出处。推送中近期线索先于两天前的背景资料。
    eligible.sort(key=lambda x: (x[0] != "evidence", x[1] != "本基金", -x[2].timestamp()))
    for tier, scope, stamp, row, title, source in eligible:
        keys = {re.sub(r"[\W_]", "", title).casefold(), row["url"].split("?")[0]}
        if row.get("cluster"):
            keys.add("cluster:" + str(row["cluster"]))
        counts = brief["counts"][tier]
        if keys & seen_keys:
            counts["duplicate"] += 1
            continue
        seen_keys.update(keys)
        counts["kept"] += 1
        if tier == "evidence":
            news.append(dict(row, title=title, source=f"{source}（{scope}）"))
        digest.append((tier, scope, stamp, row, title, source))
    for tier, scope, stamp, row, title, source in sorted(digest, key=lambda e: limit - e[2] >= timedelta(hours=48)):
        check = _check_next(symbol, title, scope)
        if len(brief["stories"]) < 2 and (scope, check) not in shown:
            shown.add((scope, check))
            brief["stories"].append({"tier": tier, "scope": scope, "title": title, "url": row["url"],
                                     "time": stamp.strftime("%m-%d %H:%M"), "source": source,
                                     "age_hours": int((limit - stamp).total_seconds() // 3600),
                                     "check": check})
    return news, brief


def render(brief):
    n = brief["counts"]["evidence"]["kept"]
    lines = [f"  - 截至北京时间 {brief['asOf']}，近7天官方标题 {n} 条"
             f"（{LABEL[brief['evidence']]}），媒体源{LABEL[brief['discovery']]}"]
    for story in brief["stories"]:
        kind = "官方标题" if story["tier"] == "evidence" else "媒体待核，不参与评级"
        age = "背景资料 · " if story["age_hours"] >= 48 else ""
        lines.append(f"  - {age}{story['scope']} · {kind} · {story['time']} {story['source']} "
                     f"[{story['title']}]({story['url']})。{story['check']}。")
    if not brief["stories"]:
        lines.append("  - 没有符合时间和关联要求的标题，无法判断新闻影响。")
    return lines
