#!/usr/bin/env python3
"""Headless daily runner for CI: multi-ticker analysis -> static site + WeChat push.

设计目标（与上游解耦）：
  - 只消费 tradingagents 的公开 API（TradingAgentsGraph.propagate / save_reports），
    不改动上游任何模块；上游升级时本脚本随 fork rebase 即可。
  - 无 LLM key 时不报错：写出 status=unconfigured 的 latest.json 并 exit 0，
    静态站自我说明缺什么，定时任务保持绿色。
  - 单 ticker 失败不影响其余 ticker；全部失败才 exit 1。

环境变量（均可选）：
  TRADINGAGENTS_TICKERS      逗号分隔，默认 "SPY,NVDA"
  TRADINGAGENTS_ANALYSTS     逗号分隔子集，默认 "market,news,fundamentals"
  TRADINGAGENTS_LLM_PROVIDER 由 default_config 读取（default: openai）
  PUSHPLUS_TOKEN             微信推送 token，缺省跳过推送
  PAGES_URL                  推送消息里的报告站链接
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CST = timezone(timedelta(hours=8))

RATING_TIERS = ["Sell", "Underweight", "Hold", "Overweight", "Buy"]

HISTORY_CAP = 60

NEWS_EXPORT_VERSION = 1
YAHOO_HISTORY_LIMIT = 1260
YAHOO_AUTO_ADJUSTMENT = "split-and-dividend-adjusted"
TECHNICAL_INDICATOR_VERSION = "ta-indicators-v1"
_NEWS_ITEM_FIELDS = (
    "title",
    "summary",
    "url",
    "source",
    "published_at",
    "fetched_at",
    "ticker",
    "source_tier",
)


def _point_in_time_cutoff(
    trade_date: str,
    *,
    now: str | datetime | None = None,
) -> str:
    trade_day = datetime.strptime(trade_date, "%Y-%m-%d").replace(
        tzinfo=timezone.utc
    )
    end_of_day = trade_day + timedelta(days=1) - timedelta(seconds=1)
    if isinstance(now, str):
        current = datetime.fromisoformat(now.replace("Z", "+00:00"))
    elif isinstance(now, datetime):
        current = now
    else:
        current = datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    current = current.astimezone(timezone.utc).replace(microsecond=0)
    if current < trade_day:
        raise ValueError("trade_date cannot be in the future")
    cutoff = min(end_of_day, current)
    return cutoff.isoformat().replace("+00:00", "Z")


def _corporate_actions_from_news(
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    actions = []
    for item in items:
        title = str(item.get("title") or "")
        published_at = str(item.get("publishedAt") or "")
        if (
            str(item.get("sourceTier") or "").lower() != "evidence"
            or "份额拆分" not in title
            or len(published_at) < 10
        ):
            continue
        stamp = _china_time(published_at)
        if stamp is None:
            continue
        actions.append({
            "type": "fund_share_split_notice",
            "date": stamp.date().isoformat(),
            "title": title,
            "url": str(item.get("url") or ""),
            "source": str(item.get("source") or ""),
        })
    return actions


def _failed_news_bundle(
    *,
    query_type: str,
    ticker: str | None,
    start_date: str,
    end_date: str,
    generated_at: str,
) -> dict[str, Any]:
    """Return a public-safe bundle when the aggregator itself cannot run."""
    return {
        "status": "failed",
        "query_type": query_type,
        "ticker": ticker,
        "start_date": start_date,
        "end_date": end_date,
        "fetched_at": generated_at,
        "items": [],
        "source_statuses": [
            {"source": "news exporter", "status": "failed", "item_count": 0}
        ],
    }


def _public_news_bundle(bundle: Any, fallback: dict[str, Any]) -> dict[str, Any]:
    """Keep the export limited to the stable aggregator contract.

    The aggregator already hides vendor request details.  This defensive
    projection also protects the static site if a future collector adds debug
    metadata or a monkeypatched/third-party adapter returns an exception value.
    """
    if not isinstance(bundle, dict):
        return fallback

    result = {
        key: bundle.get(key, fallback[key])
        for key in ("status", "query_type", "ticker", "start_date", "end_date", "fetched_at")
    }
    result["items"] = [
        {field: item.get(field) for field in _NEWS_ITEM_FIELDS}
        for item in bundle.get("items", [])
        if isinstance(item, dict)
    ]
    result["source_statuses"] = [
        {
            "source": str(status.get("source", "unknown source")),
            "status": str(status.get("status", "failed")),
            "item_count": int(status.get("item_count", 0) or 0),
        }
        for status in bundle.get("source_statuses", [])
        if isinstance(status, dict)
    ]
    return result


def _news_item_key(item: dict[str, Any]) -> tuple[str, str]:
    """Return a deterministic cross-bundle key, ignoring common URL tracking."""
    title = " ".join(str(item.get("title", "")).casefold().split())
    url = str(item.get("url", "")).strip()
    try:
        parsed = urlsplit(url)
        query = [
            (key, value)
            for key, value in parse_qsl(parsed.query, keep_blank_values=True)
            if not key.lower().startswith("utm_")
        ]
        url = urlunsplit(
            (
                parsed.scheme.lower(),
                parsed.netloc.lower(),
                parsed.path,
                urlencode(sorted(query)),
                "",
            )
        )
    except ValueError:
        pass
    return url, title


def _merge_news_items(bundles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Combine global and ticker news without duplicate stories."""
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for bundle in bundles:
        for item in bundle["items"]:
            key = _news_item_key(item)
            if key in seen:
                continue
            seen.add(key)
            items.append(item)
    return sorted(items, key=lambda item: str(item.get("published_at") or ""), reverse=True)


def write_news_export(
    data_dir: Path,
    *,
    tickers: list[str],
    trade_date: str,
    generated_at: str,
) -> dict[str, Any]:
    """Fetch independent news and write the static site's stable v1 contract.

    News is supplemental to the LLM workflow: every retrieval failure becomes a
    safe ``failed`` bundle rather than aborting ticker analysis or leaking a
    request URL, credential, or raw exception to the public artifact.
    """
    global_fallback = _failed_news_bundle(
        query_type="global",
        ticker=None,
        start_date=trade_date,
        end_date=trade_date,
        generated_at=generated_at,
    )
    ticker_bundles: dict[str, dict[str, Any]] = {}
    try:
        from tradingagents.dataflows.news_aggregator import (
            get_global_news_bundle,
            get_news_bundle,
        )
    except Exception:  # a partial install still gets a valid public artifact
        get_global_news_bundle = None
        get_news_bundle = None

    if get_global_news_bundle is None:
        global_bundle = global_fallback
    else:
        try:
            global_bundle = _public_news_bundle(
                get_global_news_bundle(trade_date), global_fallback
            )
        except Exception:  # supplemental data must not fail the analysis job
            global_bundle = global_fallback

    for ticker in tickers:
        fallback = _failed_news_bundle(
            query_type="ticker",
            ticker=ticker,
            start_date=trade_date,
            end_date=trade_date,
            generated_at=generated_at,
        )
        try:
            if get_news_bundle is None:
                raise RuntimeError("news aggregator unavailable")
            bundle = get_news_bundle(ticker, trade_date, trade_date)
            ticker_bundles[ticker] = _public_news_bundle(bundle, fallback)
        except Exception:  # supplemental data must not fail the analysis job
            ticker_bundles[ticker] = fallback

    all_bundles = [global_bundle, *ticker_bundles.values()]
    statuses = {str(bundle.get("status", "failed")) for bundle in all_bundles}
    if statuses == {"failed"}:
        status = "failed"
    elif statuses <= {"unavailable", "failed"}:
        status = "unavailable"
    elif statuses & {"failed", "unavailable", "partial", "partial_empty"}:
        status = "partial"
    else:
        status = "ok"

    payload = {
        "version": NEWS_EXPORT_VERSION,
        "status": status,
        "generated_at": generated_at,
        "trade_date": trade_date,
        "global": global_bundle,
        "tickers": ticker_bundles,
        "items": _merge_news_items(all_bundles),
    }
    (data_dir / "news.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return payload


def normalize_ticker(raw: str) -> str:
    """标准化标的代码：A股 6 位数字自动补交易所后缀，方便手机输入。

    6/5/9 开头（沪A/沪基金ETF/沪B）→ .SS；0/1/2/3 开头（深A/深基金/深B/创业板）→ .SZ。
    已带后缀或美股字母代码原样返回。
    """
    t = raw.strip().upper()
    if not t or "." in t:
        return "3887.HK" if t == "03887.HK" else t
    if t in {"03887", "3887"}:
        return "3887.HK"
    if t.isdigit() and len(t) == 6:
        return t + (".SS" if t[0] in "569" else ".SZ")
    return t


def _china_time(value: Any) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp.astimezone(CST) if stamp.tzinfo else stamp.replace(tzinfo=CST)


def _closing_rows(symbol: str) -> list[dict[str, Any]]:
    import requests

    base = os.environ.get("EVIDENCE_MARKET_API_URL", "").strip() or (
        f"{os.environ.get('PAGES_URL', '').rstrip('/')}/api/market"
    )
    if not base.startswith("https://"):
        return []
    params = {"symbol": symbol, "timeframe": "5m", "limit": 200}
    profile = _workflow_identity().get("profileId")
    if profile:
        params["profile"] = profile
    try:
        response = requests.get(base, params=params, timeout=15)
        if response.status_code != 200:
            return []
        data = response.json()
    except (requests.RequestException, ValueError):
        return []
    rows = data.get("data") if isinstance(data, dict) else None
    return rows if isinstance(rows, list) else []


def _tencent_closing_rows(symbol: str) -> list[dict[str, Any]]:
    """工作台无数据时直取监控器使用的腾讯不复权五分钟线。"""
    import requests

    code, _, suffix = symbol.partition(".")
    if suffix not in {"SS", "SZ"} or len(code) != 6 or not code.isdigit():
        return []
    key = ("sh" if suffix == "SS" else "sz") + code
    try:
        response = requests.get(
            "https://ifzq.gtimg.cn/appstock/app/kline/mkline",
            params={"param": f"{key},m5,,200"}, timeout=15,
        )
        response.raise_for_status()
        payload = response.json()
        if payload["code"] != 0:
            return []
        closes = []
        for row in payload["data"][key]["m5"]:
            stamp = datetime.strptime(row[0], "%Y%m%d%H%M").replace(tzinfo=CST)
            if stamp.strftime("%Y%m%d%H%M") != row[0]:
                return []
            if (stamp.hour, stamp.minute) != (15, 0):
                continue
            opening, close, high, low, volume = map(float, row[1:6])
            if (not all(math.isfinite(n) for n in (opening, close, high, low, volume))
                    or volume < 0 or not 0 < low <= min(opening, close) <= max(opening, close) <= high):
                return []
            closes.append({"ts": stamp.isoformat(), "close": close})
        return closes
    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError, OverflowError) as exc:
        print(f"[CN_CLOSE] {symbol} tencent-m5 {type(exc).__name__}")
        return []


def _check_cn_closes(bars, intraday, trade_date):
    """Check the two closes used in the daily return, using Shanghai session dates."""
    def prices(rows, require_final=False):
        values = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            stamp = _china_time(row.get("ts"))
            if stamp is None or stamp.date().isoformat() > trade_date:
                continue
            if require_final and (stamp.hour, stamp.minute, stamp.second) != (15, 0, 0):
                continue
            try:
                price = float(row.get("close"))
            except (TypeError, ValueError):
                continue
            if price > 0 and math.isfinite(price):
                values.setdefault(stamp.date().isoformat(), []).append(price)
        return values

    daily = prices(bars)
    if trade_date not in daily:
        return "MISSING_TARGET_DATE_BAR"
    final = prices(intraday, True)
    for day in sorted(set(daily) | set(final), reverse=True)[:2]:
        if day not in daily or day not in final:
            return "CN_CLOSE_UNCONFIRMED"
        if any(max(v) - min(v) > 1e-6 for v in (daily[day], final[day])):
            return "CN_CLOSE_CONFLICT"
        if abs(daily[day][0] - final[day][0]) > 1e-6:
            print(f"[CN_CLOSE] target={trade_date} day={day} "
                  f"daily={daily[day][0]} final_1500={final[day][0]}")
            return "CN_CLOSE_MISMATCH" if day == trade_date else "CN_PREVIOUS_CLOSE_MISMATCH"
    if len(daily) < 2:
        return "CN_PREVIOUS_CLOSE_UNCONFIRMED"
    return None


def _direct_cn_daily(symbol: str, trade_date: str) -> dict[str, Any] | None:
    """取截至目标日的完整腾讯前复权序列，收盘和前收仍须用分钟线核验。"""
    import requests

    code, _, suffix = symbol.partition(".")
    if suffix not in {"SS", "SZ"} or len(code) != 6 or not code.isdigit():
        return None
    key = ("sh" if suffix == "SS" else "sz") + code

    def unavailable(reason):
        print(f"[CN_DAILY] {symbol} target={trade_date} tencent-qfq {reason}")
        return None

    try:
        # 不指定截止日时，腾讯可能追加一根只保留两位小数的临时 ETF 日线。
        response = requests.get(
            "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
            params={"param": f"{key},day,,{trade_date},640,qfq"}, timeout=15,
        )
        if response.status_code != 200:
            return unavailable(f"http={response.status_code}")
        payload = response.json()
        if payload["code"] != 0:
            return unavailable("provider_error")
        rows = payload["data"][key]["qfqday"]
        if len(rows) < 200:
            return unavailable(f"short_series rows={len(rows)}")
        if rows[-1][0] != trade_date:
            return unavailable("wrong_end_date")
        bars = []
        for row in rows:
            day, opening, close, high, low, volume = row[:6]
            if datetime.strptime(day, "%Y-%m-%d").weekday() >= 5:
                return unavailable("weekend_bar")
            stamp = day + "T07:00:00Z"
            if bars and stamp <= bars[-1]["ts"]:
                return unavailable("unordered_series")
            prices = [float(value) for value in (opening, high, low, close)]
            if not all(math.isfinite(v) and v > 0 for v in prices):
                return unavailable("invalid_price")
            bars.append({"ts": stamp, "open": prices[0], "high": prices[1], "low": prices[2],
                         "close": prices[3], "volume": float(volume), "adjustment": "qfq"})
    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError, OverflowError) as exc:
        return unavailable(type(exc).__name__)
    return {
        "bars": bars,
        "sources": [{"source": "tencent-qfq-direct", "sourceTier": "evidence",
                     "asOf": bars[-1]["ts"], "fetchedAt": datetime.now(timezone.utc).isoformat()}],
        "indicators": _calculate_technical_snapshot(bars),
    }


def _load_workbench_daily(symbol: str, trade_date: str) -> dict[str, Any] | None:
    """读取生产工作台已经校验和去重的前复权日线。"""
    import requests

    base = (
        os.environ.get("EVIDENCE_MARKET_API_URL", "").strip()
        or f"{os.environ.get('PAGES_URL', '').rstrip('/')}/api/market"
    )
    if not base.startswith("https://"):
        return None
    try:
        params: dict[str, Any] = {
            "symbol": symbol,
            "timeframe": "1d",
            "limit": 1260,
        }
        identity = _workflow_identity()
        if identity["scope"] == "profile":
            params["profile"] = identity["profileId"]
        response = requests.get(
            base,
            params=params,
            timeout=30,
        )
        if response.status_code != 200:
            return None
        payload = response.json()
    except (requests.RequestException, ValueError, TypeError):
        return None
    if payload.get("status") not in {"ok", "degraded", "stale"}:
        return None
    rows = payload.get("data")
    if not isinstance(rows, list) or not rows:
        return None
    bars: list[dict[str, Any]] = []
    for row in rows:
        timestamp = str(row.get("ts") or "")
        date_key = timestamp[:10]
        if symbol.endswith((".SS", ".SZ")):
            local = _china_time(timestamp)
            if local is None:
                continue
            date_key = local.date().isoformat()
        if not timestamp or date_key > trade_date:
            continue
        bars.append({
            "ts": timestamp,
            "open": row.get("open"),
            "high": row.get("high"),
            "low": row.get("low"),
            "close": row.get("close"),
            "volume": row.get("volume"),
            "adjustment": row.get("adjustment") or "unknown",
        })
    if not bars:
        return None
    fetched_at = datetime.now(timezone.utc).isoformat()
    sources = []
    for row in payload.get("sources") or []:
        sources.append({
            "source": row.get("source") or "workbench-market",
            "asOf": row.get("asOf") or row.get("as_of") or payload.get("asOf"),
            "fetchedAt": row.get("fetchedAt") or row.get("fetched_at") or fetched_at,
            "sourceTier": (
                "evidence"
                if row.get("quality") == "good" and row.get("adjustment") == "qfq"
                else "discovery"
            ),
        })
    if not sources:
        for source in sorted({str(row.get("source") or "") for row in rows} - {""}):
            sources.append({
                "source": source,
                "asOf": payload.get("asOf"),
                "fetchedAt": fetched_at,
                "sourceTier": "evidence",
            })
    return {
        "bars": bars,
        "sources": sources,
        "indicators": (
            _calculate_technical_snapshot(sorted(bars, key=lambda b: _china_time(b["ts"])))
            if symbol.endswith((".SS", ".SZ")) and len(bars) != len(rows)
            else payload.get("indicators") or {}
        ),
    }


def _load_workbench_news(symbol: str, trade_date: str, tier: str = "evidence") -> dict[str, Any]:
    """读取工作台新闻账本，并在建包前执行 point-in-time 截断。"""
    import requests

    base = (
        os.environ.get("EVIDENCE_NEWS_API_URL", "").strip()
        or f"{os.environ.get('PAGES_URL', '').rstrip('/')}/api/news"
    )
    empty = {"items": [], "sources": [], "status": "failed"}
    if not base.startswith("https://"):
        return empty
    try:
        params: dict[str, Any] = {
            "symbol": symbol,
            "tier": tier,
            "limit": 200,
        }
        if os.environ.get("TRADINGAGENTS_CN_ETF_DIRECT") == "1":
            params["to"] = min(_point_in_time_cutoff(trade_date), trade_date + "T08:00:00Z")
            if tier == "discovery":
                params["from"] = (_china_time(params["to"]) - timedelta(days=7)).isoformat()
                params["limit"] = 500
        identity = _workflow_identity()
        if identity["scope"] == "profile":
            params["profile"] = identity["profileId"]
        response = requests.get(
            base,
            params=params,
            timeout=20,
        )
        if response.status_code != 200:
            return empty
        payload = response.json()
    except (requests.RequestException, ValueError, TypeError):
        return empty
    if not isinstance(payload, dict) or payload.get("status") not in ("ok", "degraded", "stale", "unavailable"):
        return empty
    rows = payload.get("data")
    if not isinstance(rows, list) or not isinstance(payload.get("sources") or [], list):
        return empty
    cutoff = _point_in_time_cutoff(trade_date)
    items = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        published_at = str(row.get("published_at") or row.get("publishedAt") or "")
        if not row.get("title") or not published_at:
            continue
        if os.environ.get("TRADINGAGENTS_CN_ETF_DIRECT") != "1" and published_at > cutoff:
            continue
        items.append({
            "id": row.get("id"),
            "symbol": row.get("symbol"),
            "publisher": row.get("publisher"),
            "cluster": row.get("cluster_id"),
            "fetchedAt": row.get("version_seen_at") or row.get("fetched_at") or row.get("fetchedAt"),
            "title": row.get("title"),
            "url": row.get("url"),
            "publishedAt": published_at,
            "source": row.get("source"),
            "sourceTier": row.get("source_tier") or row.get("sourceTier") or "discovery",
        })
    sources = [
        {
            "source": row.get("source") or "workbench-news",
            "asOf": row.get("asOf") or row.get("as_of") or payload.get("asOf"),
            "fetchedAt": row.get("fetchedAt") or row.get("fetched_at"),
            "sourceTier": (
                row.get("sourceTier")
                or row.get("source_tier")
                or ("evidence" if row.get("quality") == "evidence" else "discovery")
            ),
        }
        for row in (payload.get("sources") or []) if isinstance(row, dict)
    ]
    status = "degraded" if len(rows) >= params["limit"] else payload["status"]
    return {"items": items, "sources": sources, "status": status}


def _ema_series(values: list[float], period: int) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    if len(values) < period:
        return result
    current = sum(values[:period]) / period
    result[period - 1] = current
    multiplier = 2 / (period + 1)
    for index in range(period, len(values)):
        current = (values[index] - current) * multiplier + current
        result[index] = current
    return result


def _rounded_indicator(value: float | None) -> float | None:
    return round(value, 8) if value is not None and math.isfinite(value) else None


def _calculate_technical_snapshot(bars: list[dict[str, Any]]) -> dict[str, Any]:
    """Match the workbench's deterministic daily indicator snapshot."""
    closes = [float(bar["close"]) for bar in bars]

    def simple_average(period: int) -> float | None:
        if len(closes) < period:
            return None
        return sum(closes[-period:]) / period

    fast = _ema_series(closes, 12)
    slow = _ema_series(closes, 26)
    macd_values = [
        fast[index] - slow[index]
        for index in range(len(closes))
        if fast[index] is not None and slow[index] is not None
    ]
    signal_values = _ema_series(macd_values, 9)
    latest_macd = macd_values[-1] if macd_values else None
    latest_signal = signal_values[-1] if signal_values else None

    rsi: float | None = None
    if len(closes) >= 15:
        changes = [
            closes[index] - closes[index - 1]
            for index in range(1, len(closes))
        ]
        average_gain = sum(max(0.0, change) for change in changes[:14]) / 14
        average_loss = sum(max(0.0, -change) for change in changes[:14]) / 14
        for change in changes[14:]:
            average_gain = (average_gain * 13 + max(0.0, change)) / 14
            average_loss = (average_loss * 13 + max(0.0, -change)) / 14
        if average_loss == 0:
            rsi = 50.0 if average_gain == 0 else 100.0
        else:
            rsi = 100 - 100 / (1 + average_gain / average_loss)

    atr: float | None = None
    eligible = [
        bar for bar in bars
        if bar.get("high") is not None and bar.get("low") is not None
    ]
    if len(eligible) >= 14:
        ranges = []
        for index, bar in enumerate(eligible):
            high = float(bar["high"])
            low = float(bar["low"])
            if index == 0:
                ranges.append(high - low)
                continue
            previous_close = float(eligible[index - 1]["close"])
            ranges.append(max(
                high - low,
                abs(high - previous_close),
                abs(low - previous_close),
            ))
        atr = sum(ranges[:14]) / 14
        for value in ranges[14:]:
            atr = (atr * 13 + value) / 14

    realized_volatility: float | None = None
    if len(closes) >= 21 and all(value > 0 for value in closes[-21:]):
        returns = [
            math.log(closes[index] / closes[index - 1])
            for index in range(len(closes) - 20, len(closes))
        ]
        mean = sum(returns) / len(returns)
        variance = sum((value - mean) ** 2 for value in returns) / max(
            1, len(returns) - 1
        )
        realized_volatility = math.sqrt(variance * 252) * 100

    adjustments = {
        str(bar.get("adjustment"))
        for bar in bars
        if isinstance(bar.get("adjustment"), str) and bar.get("adjustment")
    }
    missing_adjustment = any(not bar.get("adjustment") for bar in bars)
    adjustment = (
        "none" if not adjustments
        else next(iter(adjustments))
        if len(adjustments) == 1 and not missing_adjustment
        else "unknown"
    )
    return {
        "version": TECHNICAL_INDICATOR_VERSION,
        "bars": len(bars),
        "asOf": bars[-1]["ts"] if bars else None,
        "adjustment": adjustment,
        "ma20": _rounded_indicator(simple_average(20)),
        "ma60": _rounded_indicator(simple_average(60)),
        "ma200": _rounded_indicator(simple_average(200)),
        "macd": _rounded_indicator(latest_macd),
        "macdSignal": _rounded_indicator(latest_signal),
        "macdHistogram": _rounded_indicator(
            latest_macd - latest_signal
            if latest_macd is not None and latest_signal is not None
            else None
        ),
        "rsi14": _rounded_indicator(rsi),
        "atr14": _rounded_indicator(atr),
        "realizedVolatility20": _rounded_indicator(realized_volatility),
        "methodology": {
            "macd": "EMA 12/26, signal EMA 9",
            "rsi": "Wilder 14",
            "atr": "Wilder 14",
            "realizedVolatility": "20-period log returns, annualized with 252",
        },
    }


def build_runtime_evidence(ticker: str, trade_date: str, *, news_brief=None) -> dict[str, Any]:
    """在模型调用前构建 point-in-time 证据包。

    A 股优先读取工作台 D1 中的前复权日线，使网页、问答和 Agent 使用同一数据口径；
    工作台不可用时才回退 Yahoo。任何无法解释的价格跳变都会阻断评级。
    """
    from cli.utils import detect_asset_type, normalize_ticker_symbol
    from tradingagents.etf_news import SECTORS, screen
    from tradingagents.evidence import build_evidence_packet

    symbol = normalize_ticker_symbol(ticker)
    asset_type = detect_asset_type(symbol).value
    cutoff = _point_in_time_cutoff(trade_date)
    direct = asset_type == "cn_etf" and os.environ.get("TRADINGAGENTS_CN_ETF_DIRECT") == "1"
    if direct:
        cutoff = min(cutoff, trade_date + "T08:00:00Z")
        workbench = _direct_cn_daily(symbol, trade_date)
        if not workbench:
            return build_evidence_packet(
                ticker=symbol, asset_type=asset_type, as_of=cutoff, bars=[],
                integrity_errors=["CN_DIRECT_SERIES_UNAVAILABLE"],
            )
    else:
        workbench = _load_workbench_daily(symbol, trade_date)
    workbench_news = _load_workbench_news(symbol, trade_date)
    warnings = []
    if direct and symbol in SECTORS:
        discovery = _load_workbench_news(symbol, trade_date, "discovery")
        rows, brief = screen(symbol, cutoff, workbench_news, discovery)
        if news_brief is not None:
            news_brief.update(brief)
        if not rows:
            warnings.append("NO_ELIGIBLE_OFFICIAL_NEWS_7D")
        if brief["evidence"] != "ok":
            warnings.append("OFFICIAL_NEWS_" + brief["evidence"].upper())
        workbench_news = {"items": rows, "sources": [
            {"source": row["source"], "sourceTier": "evidence",
             "asOf": row["publishedAt"], "fetchedAt": row["fetchedAt"]}
            for row in rows
        ]}
    elif direct:
        limit = _china_time(cutoff)
        workbench_news["items"] = [
            item for item in workbench_news["items"]
            if (stamp := _china_time(item.get("publishedAt"))) and stamp <= limit
        ]
    if workbench:
        return build_evidence_packet(
            ticker=symbol,
            asset_type=asset_type,
            as_of=cutoff,
            bars=workbench["bars"],
            indicators=workbench["indicators"],
            integrity_warnings=warnings,
            sources=[*workbench["sources"], *workbench_news["sources"]],
            news=workbench_news["items"],
            corporate_actions=_corporate_actions_from_news(
                workbench_news["items"]
            ),
        )

    import yfinance as yf

    trade_day = datetime.strptime(trade_date, "%Y-%m-%d").date()
    end_date = trade_day + timedelta(days=1)
    start_date = trade_day - timedelta(days=365 * 5 + 3)
    history = yf.Ticker(symbol).history(
        start=start_date.isoformat(),
        end=end_date.isoformat(),
        auto_adjust=True,
        actions=True,
    )
    bars: list[dict[str, Any]] = []
    dropped_incomplete_bars = 0
    dropped_target_bar = False
    if history is not None and not history.empty:
        for index, row in history.iterrows():
            timestamp = index.to_pydatetime()
            exchange_date = timestamp.date().isoformat()
            if exchange_date < start_date.isoformat() or exchange_date > trade_date:
                continue
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=timezone.utc)
            timestamp = timestamp.astimezone(timezone.utc)
            try:
                open_price = float(row.get("Open"))
                high = float(row.get("High"))
                low = float(row.get("Low"))
                close = float(row.get("Close"))
            except (TypeError, ValueError):
                dropped_incomplete_bars += 1
                dropped_target_bar = dropped_target_bar or exchange_date == trade_date
                continue
            if not all(math.isfinite(value) for value in (open_price, high, low, close)):
                dropped_incomplete_bars += 1
                dropped_target_bar = dropped_target_bar or exchange_date == trade_date
                continue
            bars.append({
                "ts": timestamp.isoformat().replace("+00:00", "Z"),
                "open": open_price,
                "high": high,
                "low": low,
                "close": close,
                "volume": row.get("Volume"),
                "adjustment": YAHOO_AUTO_ADJUSTMENT,
            })
    bars = bars[-YAHOO_HISTORY_LIMIT:]
    actions: list[dict[str, Any]] = []
    if history is not None and "Stock Splits" in history.columns:
        for index, value in history["Stock Splits"].items():
            action_date = index.date().isoformat()
            if (
                value
                and float(value) != 0
                and start_date.isoformat() <= action_date <= trade_date
            ):
                actions.append({
                    "type": "split",
                    "exDate": action_date,
                    "ratio": float(value),
                    "source": "yahoo-actions",
                })
    return build_evidence_packet(
        ticker=symbol,
        asset_type=asset_type,
        as_of=cutoff,
        bars=bars,
        indicators=_calculate_technical_snapshot(bars),
        corporate_actions=actions,
        integrity_errors=(
            ["MISSING_TARGET_DATE_BAR"]
            if bars and dropped_target_bar
            else []
        ),
        integrity_warnings=(
            ["DROPPED_INCOMPLETE_BAR"] if dropped_incomplete_bars else []
        ),
        sources=[{
            "source": "yahoo-finance",
            "asOf": cutoff,
            "fetchedAt": datetime.now(timezone.utc).isoformat(),
            "sourceTier": "discovery",
        }, *workbench_news["sources"]],
        news=workbench_news["items"],
    )


def backfill_history_report_files(data_dir: Path) -> int:
    """Record only report sections that actually exist on disk."""
    history_path = data_dir / "history.json"
    try:
        history = json.loads(history_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return 0
    if not isinstance(history, list):
        return 0

    public_root = data_dir.parent.resolve()
    reports_root = (public_root / "reports").resolve()
    enriched = 0
    for batch in history:
        for result in batch.get("results", []) if isinstance(batch, dict) else []:
            if not isinstance(result, dict) or result.get("files"):
                continue
            report = str(result.get("report") or "")
            parts = report.split("/")
            if (
                len(parts) != 4
                or parts[0] != "reports"
                or parts[3] != "complete_report.md"
                or any(
                    not part
                    or part in {".", ".."}
                    or not all(char.isalnum() or char in "._-" for char in part)
                    for part in parts[1:3]
                )
            ):
                continue
            report_dir = public_root.joinpath(*parts[:-1]).resolve()
            try:
                report_dir.relative_to(reports_root)
            except ValueError:
                continue
            complete_report = report_dir / "complete_report.md"
            if not complete_report.is_file():
                continue
            files = {
                path.stem: path.relative_to(public_root).as_posix()
                for path in sorted(report_dir.rglob("*.md"))
                if path.is_file()
            }
            if not files:
                continue
            result["files"] = files
            enriched += 1

    if enriched:
        history_path.write_text(
            json.dumps(history, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return enriched


def update_history(data_dir: Path, payload: dict, cap: int = HISTORY_CAP) -> int:
    """把本次运行追加进 history.json（同交易日同标的组合覆盖旧条目）。"""
    hist_path = data_dir / "history.json"
    try:
        history = json.loads(hist_path.read_text(encoding="utf-8"))
        if not isinstance(history, list):
            history = []
    except Exception:
        history = []

    key = (
        payload.get("trade_date"),
        tuple(sorted(r["ticker"] for r in payload.get("results", []))),
        tuple(sorted(str(r.get("report") or "") for r in payload.get("results", []))),
        (
            payload.get("identity", {}).get("runId")
            or payload.get("run", {}).get("id")
        ),
        payload.get("identity", {}).get("requestId"),
        payload.get("identity", {}).get("slotId"),
    )
    history = [
        h for h in history
        if (
            h.get("trade_date"),
            tuple(sorted(r.get("ticker", "") for r in h.get("results", []))),
            tuple(sorted(str(r.get("report") or "") for r in h.get("results", []))),
            h.get("identity", {}).get("runId") or h.get("run", {}).get("id"),
            h.get("identity", {}).get("requestId"),
            h.get("identity", {}).get("slotId"),
        ) != key
    ]
    entry = {
        "trade_date": payload.get("trade_date"),
        "generated_at": payload.get("generated_at"),
        "provider": payload.get("provider"),
        "results": [
            {
                "ticker": r["ticker"],
                "rating": r["rating"],
                "report": r["report"],
                "files": r.get("files") or {},
                "error": bool(r.get("error")),
                **({"error_code": r["error_code"]} if r.get("error_code") else {}),
                "analysis_status": r.get("analysis_status"),
                "audit_status": r.get("audit_status"),
                **({"news_brief": r["news_brief"]} if r.get("news_brief") else {}),
                "evidence_publish": r.get("evidence_publish"),
                **(
                    {"marketHistory": r["marketHistory"]}
                    if isinstance(r.get("marketHistory"), dict)
                    else {}
                ),
            }
            for r in payload.get("results", [])
        ],
    }
    for field in ("request", "run"):
        if field in payload:
            entry[field] = payload[field]
    entry["identity"] = payload.get("identity") or _legacy_identity()
    history.insert(0, entry)
    history = history[:cap]
    hist_path.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
    backfill_history_report_files(data_dir)
    return len(history)


def report_save_directory(reports_dir: Path, symbol: str, trade_date: str) -> Path:
    """Choose a versioned directory without replacing an archived report."""
    base = reports_dir / symbol / trade_date
    if not (base / "complete_report.md").exists():
        return base
    version = 2
    while (reports_dir / symbol / f"{trade_date}-v{version}").exists():
        version += 1
    return reports_dir / symbol / f"{trade_date}-v{version}"


def last_us_trading_day(now_utc: datetime | None = None) -> str:
    """最近一个已收盘/进行中的美股交易日（周末回滚到周五）。"""
    now = now_utc or datetime.now(timezone.utc)
    d = now.date()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.isoformat()


def _legacy_identity() -> dict[str, Any]:
    return {
        "scope": "legacy",
        "kind": "legacy",
        "runId": os.environ.get("GITHUB_RUN_ID", "").strip() or None,
        "profileId": None,
        "requestId": None,
        "slotId": None,
        "scheduledFor": None,
    }


def _workflow_identity() -> dict[str, Any]:
    request_id = os.environ.get("TRADINGAGENTS_REQUEST_ID", "").strip() or None
    profile_id = os.environ.get("TRADINGAGENTS_PROFILE_ID", "").strip() or None
    slot_id = os.environ.get("TRADINGAGENTS_SLOT_ID", "").strip() or None
    scheduled_for = (
        os.environ.get("TRADINGAGENTS_SCHEDULED_FOR", "").strip() or None
    )
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip() or None
    if request_id and profile_id:
        raise ValueError("profileId 与 requestId 不能同时提供")
    slot_values = (profile_id, slot_id, scheduled_for)
    if any(slot_values) and (slot_id or scheduled_for) and not all(slot_values):
        raise ValueError(
            "monitor 运行必须完整提供 profileId/slotId/scheduledFor"
        )
    if all(slot_values):
        return {
            "scope": "profile",
            "kind": "monitor",
            "runId": run_id,
            "profileId": profile_id,
            "requestId": None,
            "slotId": slot_id,
            "scheduledFor": scheduled_for,
        }
    if profile_id:
        return {
            "scope": "profile",
            "kind": "manual",
            "runId": run_id,
            "profileId": profile_id,
            "requestId": None,
            "slotId": None,
            "scheduledFor": None,
        }
    if request_id:
        return {
            "scope": "adhoc",
            "kind": "adhoc",
            "runId": run_id,
            "profileId": None,
            "requestId": request_id,
            "slotId": None,
            "scheduledFor": None,
        }
    return _legacy_identity()


def _workflow_metadata(
    analysts: list[str],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Project trusted workflow identity fields into the public run manifest."""
    identity = _workflow_identity()
    requested_kind = os.environ.get("TRADINGAGENTS_REQUEST_KIND", "").strip()
    compatible_kind = (
        requested_kind == identity["kind"]
        or requested_kind == ""
        or (identity["scope"] == "legacy" and requested_kind == "manual")
    )
    if not compatible_kind:
        raise ValueError(
            "TRADINGAGENTS_REQUEST_KIND 与运行身份不一致"
        )
    request = {
        "requestId": identity["requestId"],
        "analysts": list(analysts),
        "researchDepth": (
            os.environ.get("TRADINGAGENTS_RESEARCH_DEPTH", "").strip()
            or "standard"
        ),
        "kind": identity["kind"],
    }

    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    server = os.environ.get("GITHUB_SERVER_URL", "").strip().rstrip("/")
    repository = os.environ.get("GITHUB_REPOSITORY", "").strip().strip("/")
    run = {
        "id": run_id or None,
        "attempt": os.environ.get("GITHUB_RUN_ATTEMPT", "").strip() or None,
        "workflow": os.environ.get("GITHUB_WORKFLOW", "").strip() or None,
        "url": (
            f"{server}/{repository}/actions/runs/{run_id}"
            if server and repository and run_id
            else None
        ),
    }
    return request, run, identity


def resolve_llm_key_status() -> tuple[bool, str]:
    """判断当前 provider 的 API key 是否就绪。返回 (ready, provider)。"""
    from tradingagents.default_config import DEFAULT_CONFIG
    from tradingagents.llm_clients.api_key_env import get_api_key_env

    provider = str(DEFAULT_CONFIG.get("llm_provider", "openai")).lower()
    if os.environ.get("TRADINGAGENTS_ALLOW_KEYLESS", "").lower() in ("1", "true", "yes"):
        return True, provider
    env_name = get_api_key_env(provider)
    if env_name is None:  # ollama / bedrock 等自带凭据链
        return True, provider
    return bool(os.environ.get(env_name, "")), provider


def push_wechat(title: str, content: str) -> dict:
    """PushPlus 日报推送；与盘中事件提醒链路相互独立。无 token 时跳过。"""
    token = os.environ.get("PUSHPLUS_TOKEN", "")
    if not token:
        return {"sent": False, "reason": "no_token"}
    import requests

    try:
        resp = requests.post(
            "https://www.pushplus.plus/send",
            json={"token": token, "title": title, "content": content,
                  "template": "markdown", "channel": "wechat"},
            headers={"Content-Type": "application/json"},
            timeout=15,
        )
        data = resp.json()
        return {"sent": data.get("code") == 200, "code": data.get("code"), "msg": data.get("msg")}
    except Exception as exc:  # 推送失败不影响主流程
        return {"sent": False, "reason": str(exc)}


def publish_evidence_bundle(
    packet: dict,
    *,
    manifest: dict | None = None,
    report: str | None = None,
) -> dict:
    """把本次确定性证据包写入 D1；未配置或失败时不泄露响应正文。"""
    endpoint = os.environ.get("EVIDENCE_API_URL", "").strip()
    token = os.environ.get("EVIDENCE_WRITE_TOKEN", "").strip()
    if not endpoint or not token:
        return {"published": False, "reason": "not_configured"}

    import requests

    payload: dict = {
        "packet": packet,
        "identity": _workflow_identity(),
    }
    if manifest is not None and report is not None:
        payload.update({"manifest": manifest, "report": report})
    try:
        json.dumps(payload, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        return {"published": False, "reason": "invalid_payload"}
    try:
        response = requests.post(
            endpoint,
            json=payload,
            headers={
                "authorization": f"Bearer {token}",
                "content-type": "application/json",
            },
            timeout=20,
        )
    except requests.RequestException:
        return {"published": False, "reason": "network_error"}
    if response.status_code != 201:
        return {
            "published": False,
            "reason": "http_error",
            "status": response.status_code,
        }
    return {"published": True, "status": response.status_code}


def run_ticker(ticker: str, trade_date: str, analysts: list[str], reports_dir: Path) -> dict:
    """跑单个 ticker 的完整多智能体分析，返回结果摘要 dict。"""
    from cli.utils import detect_asset_type, normalize_ticker_symbol
    from tradingagents.default_config import DEFAULT_CONFIG
    from tradingagents.evidence import EvidenceValidationError
    from tradingagents.graph.trading_graph import TradingAgentsGraph

    symbol = normalize_ticker_symbol(ticker)
    news_brief = {}
    try:
        options = {"news_brief": news_brief} if os.environ.get("TRADINGAGENTS_CN_ETF_DIRECT") == "1" else {}
        evidence_packet = build_runtime_evidence(symbol, trade_date, **options)
    except EvidenceValidationError:
        return {
            "ticker": symbol,
            "rating": None,
            "report": None,
            "files": {},
            "decision_excerpt": "",
            "analysis_status": "data_validation_failed",
            "audit_status": "invalidated",
            "evidence_publish": {
                "published": False,
                "reason": "invalid_payload",
            },
            "error": "evidence validation failed; model run skipped",
        }
    asset_type = detect_asset_type(symbol).value
    issue = None
    if symbol.endswith((".SS", ".SZ")) and asset_type == "cn_etf" and evidence_packet.get("canRate"):
        intraday = _closing_rows(symbol)
        source = "workbench"
        if not intraday and os.environ.get("TRADINGAGENTS_CN_ETF_DIRECT") == "1":
            intraday = _tencent_closing_rows(symbol)
            source = "tencent-m5-direct"
        bars = evidence_packet.get("bars", [])
        issue = _check_cn_closes(bars, intraday, trade_date)
        print(f"[CN_CLOSE] {symbol} target={trade_date} source={source} "
              f"result={issue or 'confirmed'} closes={[row['close'] for row in bars[-2:]]}")
    if issue:
        return {
            "ticker": symbol, "rating": None, "report": None, "files": {},
            "decision_excerpt": "", "analysis_status": "data_validation_failed",
            "audit_status": "invalidated", "error": issue, "error_code": issue,
            "evidence_publish": {"published": False, "reason": issue},
        }
    evidence_publish = publish_evidence_bundle(evidence_packet)
    if not evidence_packet.get("canRate"):
        return {
            "ticker": symbol,
            "rating": None,
            "report": None,
            "files": {},
            "decision_excerpt": "",
            "analysis_status": evidence_packet.get("status", "not_rated"),
            "audit_status": "invalidated" if evidence_packet.get("status") == "data_validation_failed" else "legacy_unverified",
            "evidence_publish": evidence_publish,
            "error_code": (evidence_packet.get("integrity", {}).get("errors") or ["NOT_RATEABLE"])[0],
            "error": ", ".join(evidence_packet.get("integrity", {}).get("errors", []))
            or "evidence validation failed; model run skipped",
        }
    config = DEFAULT_CONFIG.copy()
    ta = TradingAgentsGraph(selected_analysts=analysts, debug=False, config=config)
    final_state, rating = ta.propagate(
        symbol,
        trade_date,
        asset_type=asset_type,
        evidence_packet=evidence_packet,
    )

    save_dir = report_save_directory(reports_dir, symbol, trade_date)
    ta.save_reports(final_state, symbol, save_path=save_dir, evidence_packet=evidence_packet)
    manifest_path = save_dir / "report_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["identity"] = _workflow_identity()
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if manifest.get("analysisStatus") != "rated" or (news_brief and manifest.get("auditStatus") != "verified"):
        rating = "Not Rated"

    # 各 agent 分报告的相对路径映射，供前端按角色分 tab 阅读
    files: dict[str, str] = {}
    for md in sorted(save_dir.rglob("*.md")):
        rel = str(md.relative_to(reports_dir.parent)).replace(os.sep, "/")
        files[md.stem] = rel

    decision_md = str(final_state.get("final_trade_decision", "")).strip()
    evidence_publish = publish_evidence_bundle(
        evidence_packet,
        manifest=manifest,
        report=files.get("complete_report"),
    )
    return {
        "ticker": symbol,
        "rating": rating,
        "report": files.get("complete_report"),
        "files": files,
        "decision_excerpt": decision_md[:400] if rating != "Not Rated" else "",
        **({"news_brief": news_brief} if news_brief else {}),
        "analysis_status": manifest.get("analysisStatus", "not_rated"),
        "audit_status": manifest.get("auditStatus", "legacy_unverified"),
        "evidence_publish": evidence_publish,
        "marketHistory": (manifest.get("evidence") or {}).get("marketHistory"),
        "error": None,
    }


def build_push_message(trade_date: str, results: list[dict], provider: str) -> tuple[str, str]:
    from tradingagents.etf_news import render

    def label(row):
        if row.get("news_brief") and (row.get("analysis_status") != "rated"
                                      or row.get("audit_status") != "verified"
                                      or row.get("rating") not in RATING_TIERS):
            return "未评级"
        return row["rating"]

    ok = [r for r in results if not r.get("error")]
    bad = [r for r in results if r.get("error")]
    tags = " ".join(f"{r['ticker']}:{label(r)}" for r in ok) or "全部失败"
    title = f"TradingAgents 日报 {trade_date} | {tags}"

    lines = [f"## TradingAgents 每日决策 ({trade_date})", ""]
    for r in ok:
        lines.append(f"- **{r['ticker']}** → **{label(r)}**")
        if r.get("news_brief"):
            if label(r) == "未评级":
                lines.append("  - 报告已生成，证据或评级校验未通过，暂不显示方向。")
            lines.extend(render(r["news_brief"]))
    if bad:
        lines.append("")
        lines.append("**失败** " + ", ".join(f"{r['ticker']}({r.get('error_code') or '分析异常'})" for r in bad))
    site = os.environ.get("PAGES_URL", "")
    if site:
        lines += ["", f"[查看完整多智能体报告]({site})"]
    lines += ["", f"---\n*provider: {provider} · TradingAgents 日报 PushPlus*"]
    return title, "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run daily multi-agent analysis and build the static site payload.")
    parser.add_argument("--tickers", default=os.environ.get("TRADINGAGENTS_TICKERS", "SPY,NVDA"))
    parser.add_argument("--date", default="", help="交易日 YYYY-MM-DD，默认最近一个美股交易日")
    parser.add_argument("--analysts", default=os.environ.get("TRADINGAGENTS_ANALYSTS", "market,news,fundamentals"))
    parser.add_argument("--output", default=str(ROOT / "public"))
    parser.add_argument("--no-push", action="store_true", help="跳过微信推送（本地调试用）")
    args = parser.parse_args(argv)

    public_dir = Path(args.output)
    data_dir = public_dir / "data"
    reports_dir = public_dir / "reports"
    data_dir.mkdir(parents=True, exist_ok=True)

    trade_date = args.date or last_us_trading_day()
    tickers = [normalize_ticker(t) for t in args.tickers.split(",") if t.strip()]
    tickers = list(dict.fromkeys(t for t in tickers if t))
    analysts = [a.strip().lower() for a in args.analysts.split(",") if a.strip()]
    request_metadata, run_metadata, identity = _workflow_metadata(analysts)
    generated_at = datetime.now(CST).isoformat(timespec="seconds")
    news_payload = write_news_export(
        data_dir,
        tickers=tickers,
        trade_date=trade_date,
        generated_at=generated_at,
    )
    print(f"[NEWS] status={news_payload['status']}, items={len(news_payload['items'])}")

    ready, provider = resolve_llm_key_status()
    if not ready:
        payload = {
            "status": "unconfigured",
            "generated_at": generated_at,
            "trade_date": trade_date,
            "provider": provider,
            "request": request_metadata,
            "run": run_metadata,
            "identity": identity,
            "hint": (f"未检测到 {provider} 的 API key。请在仓库 Settings → Secrets 配置对应密钥"
                     "（如 DEEPSEEK_API_KEY / OPENAI_COMPATIBLE_API_KEY），并可用仓库变量"
                     " TRADINGAGENTS_LLM_PROVIDER / TRADINGAGENTS_LLM_BACKEND_URL 切换后端。"),
            "results": [],
        }
        (data_dir / "latest.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[SKIP] no API key for provider '{provider}', wrote unconfigured payload")
        return 0

    results: list[dict] = []
    for ticker in tickers:
        print(f"[RUN ] {ticker} @ {trade_date} (analysts: {','.join(analysts)})")
        try:
            res = run_ticker(ticker, trade_date, analysts, reports_dir)
            if res.get("error"):
                print(f"[FAIL] {ticker}: {res['error']}")
            else:
                print(f"[OK  ] {ticker} -> {res['rating']}")
        except Exception as exc:
            traceback.print_exc()
            res = {"ticker": ticker, "rating": None, "report": None,
                   "decision_excerpt": "", "error_code": type(exc).__name__, "error": f"{type(exc).__name__}: {exc}"}
            print(f"[FAIL] {ticker}: {res['error']}")
        results.append(res)

    ok_count = sum(1 for r in results if not r["error"])
    payload = {
        "status": "ok" if ok_count else "failed",
        "generated_at": generated_at,
        "trade_date": trade_date,
        "provider": provider,
        "analysts": analysts,
        "request": request_metadata,
        "run": run_metadata,
        "identity": identity,
        "rating_tiers": RATING_TIERS,
        "results": results,
    }
    (data_dir / "latest.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    hist_size = update_history(data_dir, payload)
    print(f"[DONE] {ok_count}/{len(results)} tickers ok, payload written, history={hist_size}")

    if not args.no_push:
        title, content = build_push_message(trade_date, results, provider)
        outcome = push_wechat(title, content)
        print(f"[DAILY_PUSHPLUS] sent={outcome.get('sent')} detail={outcome.get('msg') or outcome.get('reason', '')}")

    return 0 if ok_count else 1


if __name__ == "__main__":
    raise SystemExit(main())
