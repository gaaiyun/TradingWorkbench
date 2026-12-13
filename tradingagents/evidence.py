"""Point-in-time evidence packets shared by the UI, agents, and reports.

The packet is intentionally deterministic and provider-neutral.  Providers
only supply rows plus provenance; this module decides whether those rows are
safe enough to support a rated conclusion.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from tradingagents.dataflows.symbol_utils import normalize_symbol

SCHEMA_VERSION = "EvidencePacketV1"
_JUMP_THRESHOLD = 0.25
_MARKET_TIMEZONES = {
    "CN": "Asia/Shanghai",
    "HK": "Asia/Hong_Kong",
    "US": "America/New_York",
}


class EvidenceValidationError(ValueError):
    """Raised when a packet cannot satisfy the minimum evidence contract."""


def _iso(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise EvidenceValidationError(f"{field} is required")
    text = value.strip().replace("Z", "+00:00")
    try:
        timestamp = datetime.fromisoformat(text)
    except ValueError as exc:
        raise EvidenceValidationError(f"{field} is invalid") from exc
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _time(value: Any) -> datetime:
    return datetime.fromisoformat(_iso(value, "timestamp").replace("Z", "+00:00"))


def market_trade_date(value: Any, market: str | None) -> str:
    """Return the business date represented by a UTC market-bar timestamp."""
    timestamp = _time(value)
    timezone_name = _MARKET_TIMEZONES.get(str(market or "").upper(), "UTC")
    return timestamp.astimezone(ZoneInfo(timezone_name)).date().isoformat()


def _json(value: Any) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise EvidenceValidationError(
            "packet contains non-finite or non-serializable values"
        ) from exc


def _hashable(packet: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in packet.items() if key not in {"contentHash", "generatedAt"}}


def _content_hash(packet: Mapping[str, Any]) -> str:
    return hashlib.sha256(_json(_hashable(packet)).encode("utf-8")).hexdigest()


def _bar(row: Mapping[str, Any], as_of: datetime) -> dict[str, Any]:
    timestamp = _time(row.get("ts") or row.get("timestamp"))
    if timestamp > as_of:
        raise EvidenceValidationError("bar timestamp is in the future")
    try:
        close = float(row.get("close"))
        open_price = float(row.get("open") if row.get("open") is not None else close)
        high = float(row.get("high") if row.get("high") is not None else close)
        low = float(row.get("low") if row.get("low") is not None else close)
        volume = float(row.get("volume") or 0)
    except (TypeError, ValueError) as exc:
        raise EvidenceValidationError("bar market values must be numeric") from exc
    if not all(math.isfinite(value) for value in (open_price, high, low, close, volume)):
        raise EvidenceValidationError("bar market values must be finite")
    if close <= 0:
        raise EvidenceValidationError("bar close must be positive")
    if volume < 0:
        raise EvidenceValidationError("bar volume cannot be negative")
    if (
        min(open_price, high, low, close) <= 0
        or high < max(open_price, low, close)
        or low > min(open_price, high, close)
    ):
        raise EvidenceValidationError("bar OHLC range is invalid")
    result = {
        "ts": timestamp.isoformat().replace("+00:00", "Z"),
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    }
    adjustment = row.get("adjustment")
    if adjustment:
        result["adjustment"] = str(adjustment)
    return result


def _indicator_evidence(indicators: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    rows = []
    for name, value in sorted((indicators or {}).items()):
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            rows.append({
                "evidenceId": f"I{len(rows) + 1}",
                "name": str(name),
                "value": value,
            })
    return rows


def _derived_evidence(
    bars: list[dict[str, Any]],
    indicators: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    """Precompute reproducible arithmetic that agents must not perform."""
    if not bars:
        return []
    rows: list[dict[str, Any]] = []

    def append(
        *,
        name: str,
        value: float | int | str,
        unit: str,
        method: str,
        window: dict[str, str | int],
        input_ids: list[str],
    ) -> None:
        rows.append({
            "evidenceId": f"D{len(rows) + 1}",
            "name": name,
            "value": value,
            "unit": unit,
            "method": method,
            "window": window,
            "inputEvidenceIds": input_ids,
        })

    recent = bars[-8:]
    recent_ids = [str(row["evidenceId"]) for row in recent]
    recent_window = {
        "startEvidenceId": recent_ids[0],
        "endEvidenceId": recent_ids[-1],
        "tradingDays": len(recent),
    }
    append(
        name="recentWindowTradingDays",
        value=len(recent),
        unit="trading_days",
        method="count_market_bars",
        window=recent_window,
        input_ids=recent_ids,
    )
    if len(recent) >= 2:
        append(
            name="recentWindowCloseChangePct",
            value=round(
                (recent[-1]["close"] / recent[0]["close"] - 1) * 100,
                8,
            ),
            unit="percent",
            method="close_change_pct",
            window=recent_window,
            input_ids=[recent_ids[0], recent_ids[-1]],
        )
    if len(bars) >= 2:
        previous, latest = bars[-2:]
        previous_id = str(previous["evidenceId"])
        latest_id = str(latest["evidenceId"])
        append(
            name="latestCloseChangePct",
            value=round(
                (latest["close"] / previous["close"] - 1) * 100,
                8,
            ),
            unit="percent",
            method="close_change_pct",
            window={
                "startEvidenceId": previous_id,
                "endEvidenceId": latest_id,
            },
            input_ids=[previous_id, latest_id],
        )

    latest = bars[-1]
    latest_id = str(latest["evidenceId"])
    numeric_indicators: dict[str, float] = {}
    for name in ("atr14", "ma20", "ma60", "rsi14"):
        try:
            value = float((indicators or {}).get(name))
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            numeric_indicators[name] = value
    indicator_ids = {
        str(row["name"]): str(row["evidenceId"])
        for row in _indicator_evidence(indicators)
    }
    if "atr14" in numeric_indicators:
        append(
            name="atrPctOfLatestClose",
            value=round(
                numeric_indicators["atr14"] / latest["close"] * 100,
                8,
            ),
            unit="percent",
            method="ratio_to_latest_close_pct",
            window={"asOfEvidenceId": latest_id},
            input_ids=[indicator_ids["atr14"], latest_id],
        )
    for average_name, derived_name in (
        ("ma20", "closeVsMa20Pct"),
        ("ma60", "closeVsMa60Pct"),
    ):
        average = numeric_indicators.get(average_name)
        if average is None or average == 0:
            continue
        append(
            name=derived_name,
            value=round((latest["close"] / average - 1) * 100, 8),
            unit="percent",
            method="close_vs_moving_average_pct",
            window={"asOfEvidenceId": latest_id},
            input_ids=[latest_id, indicator_ids[average_name]],
        )
    if {"ma20", "ma60"}.issubset(numeric_indicators):
        ma20 = numeric_indicators["ma20"]
        ma60 = numeric_indicators["ma60"]
        alignment = (
            "bearish"
            if latest["close"] < ma20 < ma60
            else "bullish"
            if latest["close"] > ma20 > ma60
            else "none"
        )
        append(
            name="strictMovingAverageAlignment",
            value=alignment,
            unit="categorical",
            method="deterministic_comparison",
            window={"asOfEvidenceId": latest_id},
            input_ids=[
                latest_id,
                indicator_ids["ma20"],
                indicator_ids["ma60"],
            ],
        )
    if "rsi14" in numeric_indicators:
        for name, value in (
            ("rsiOversoldThreshold", 30),
            ("rsiMidlineThreshold", 50),
            ("rsiOverboughtThreshold", 70),
        ):
            append(
                name=name,
                value=value,
                unit="rsi_points",
                method="configured_technical_convention",
                window={"asOfEvidenceId": indicator_ids["rsi14"]},
                input_ids=[indicator_ids["rsi14"]],
            )
    return rows


def _news(row: Mapping[str, Any], as_of: datetime) -> dict[str, Any] | None:
    published = row.get("publishedAt") or row.get("published_at")
    if not published:
        return None
    timestamp = _time(published)
    if timestamp > as_of:
        return None
    result = {
        "id": str(row.get("id") or ""),
        "title": str(row.get("title") or "")[:300],
        "publishedAt": timestamp.isoformat().replace("+00:00", "Z"),
        "url": str(row.get("url") or ""),
        "source": str(row.get("source") or ""),
        "sourceTier": str(row.get("sourceTier") or row.get("source_tier") or "discovery"),
    }
    if not result["title"]:
        return None
    return result


def build_evidence_packet(
    *,
    ticker: str,
    asset_type: str,
    as_of: str,
    bars: list[Mapping[str, Any]],
    indicators: Mapping[str, Any] | None = None,
    sources: list[Mapping[str, Any]] | None = None,
    corporate_actions: list[Mapping[str, Any]] | None = None,
    news: list[Mapping[str, Any]] | None = None,
    financials: Mapping[str, Any] | None = None,
    integrity_errors: list[str] | None = None,
    integrity_warnings: list[str] | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Build a validated, point-in-time packet.

    The packet never invents missing rows.  A provider can return a degraded
    packet, but a corporate-action jump on an unadjusted series is explicitly
    non-rateable. Extreme single-stock gaps are retained as warnings because
    earnings and other company events can legitimately move equities by more
    than the ETF continuity threshold.
    """

    cutoff = _time(as_of)
    generated = _iso(generated_at or datetime.now(timezone.utc).isoformat(), "generatedAt")
    symbol = normalize_symbol(ticker)
    normalized_bars = sorted(
        [_bar(row, cutoff) for row in (bars or [])],
        key=lambda row: row["ts"],
    )
    for index, row in enumerate(normalized_bars, start=1):
        row["evidenceId"] = f"M{index}"
    actions = [
        {"evidenceId": f"CA{index}", **dict(action)}
        for index, action in enumerate((corporate_actions or []), start=1)
    ]
    errors: list[str] = list(integrity_errors or [])
    warnings: list[str] = list(integrity_warnings or [])

    for previous, current in zip(normalized_bars, normalized_bars[1:], strict=False):
        previous_close = previous["close"]
        change = abs(current["close"] / previous_close - 1) if previous_close else 0
        if change < _JUMP_THRESHOLD:
            continue
        nearby_action = any(
            action.get("type") != "fund_share_split_notice"
            and str(action.get("exDate") or action.get("date") or "")[:10]
            == current["ts"][:10]
            for action in actions
        )
        if not nearby_action and asset_type in {"cn_etf", "us_etf"}:
            errors.append("UNEXPLAINED_PRICE_JUMP")
        elif not nearby_action:
            warnings.append("EXTREME_PRICE_MOVE")
        elif str(current.get("adjustment") or previous.get("adjustment") or "none").lower() in {
            "none",
            "raw",
            "unadjusted",
        }:
            errors.append("CORPORATE_ACTION_UNADJUSTED")
        else:
            warnings.append("CORPORATE_ACTION_PRESENT")

    normalized_news = [
        item for row in (news or []) if (item := _news(row, cutoff)) is not None
    ]
    for index, row in enumerate(normalized_news, start=1):
        row["evidenceId"] = f"N{index}"
    source_rows = [
        {
            "evidenceId": f"S{index}",
            "source": str(row.get("source") or "unknown"),
            "asOf": row.get("asOf") or row.get("as_of"),
            "fetchedAt": row.get("fetchedAt") or row.get("fetched_at"),
            "sourceTier": str(row.get("sourceTier") or row.get("source_tier") or "discovery"),
        }
        for index, row in enumerate((sources or []), start=1)
    ]
    indicator_rows = _indicator_evidence(indicators)
    derived_rows = _derived_evidence(normalized_bars, indicators)
    status = "ok"
    if errors:
        status = "data_validation_failed"
    elif not normalized_bars:
        status = "unavailable"
    elif not source_rows or any(row["source"] == "unknown" for row in source_rows):
        status = "degraded"

    packet: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "status": status,
        "canRate": status in {"ok", "degraded"} and bool(normalized_bars),
        "asOf": cutoff.isoformat().replace("+00:00", "Z"),
        "generatedAt": generated,
        "instrument": {
            "symbol": symbol,
            "inputSymbol": str(ticker),
            "assetType": str(asset_type),
            "market": (
                "CN" if symbol.endswith((".SS", ".SZ"))
                else "HK" if symbol.endswith(".HK")
                else "US"
            ),
        },
        "bars": normalized_bars,
        "indicators": dict(indicators or {}),
        "indicatorEvidence": indicator_rows,
        "derivedEvidence": derived_rows,
        "corporateActions": actions,
        "financials": dict(financials or {}),
        "news": normalized_news,
        "sources": source_rows,
        "integrity": {
            "barCount": len(normalized_bars),
            "newsCount": len(normalized_news),
            "indicatorCount": len(indicator_rows),
            "derivedCount": len(derived_rows),
            "errors": sorted(set(errors)),
            "warnings": sorted(set(warnings)),
            "pointInTime": True,
        },
    }
    packet["contentHash"] = _content_hash(packet)
    return packet


def validate_evidence_packet(packet: Mapping[str, Any]) -> None:
    if not isinstance(packet, Mapping):
        raise EvidenceValidationError("packet must be an object")
    if packet.get("schemaVersion") != SCHEMA_VERSION:
        raise EvidenceValidationError("unsupported evidence schema")
    if not packet.get("contentHash") or packet.get("contentHash") != _content_hash(packet):
        raise EvidenceValidationError("contentHash is invalid")
    if packet.get("status") == "data_validation_failed" and packet.get("canRate"):
        raise EvidenceValidationError("failed packets cannot be rateable")
    instrument = packet.get("instrument")
    if not isinstance(instrument, Mapping) or not instrument.get("symbol"):
        raise EvidenceValidationError("instrument identity is required")
