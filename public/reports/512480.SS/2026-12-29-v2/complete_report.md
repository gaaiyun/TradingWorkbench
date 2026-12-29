# Trading Analysis Report: 512480.SS

Generated: 2026-12-29T14:39:59.622774+00:00

Analysis status: `rated` · Audit status: `verified`

Evidence as of: 2026-12-29T08:00:00Z · content hash: `258e5579b74c8522152881f1fc3079733e93d4bd308912e8876d843b7772f429`

Evidence claim validation: `passed`

## Evidence Snapshot

- Status `ok`; as of `2026-12-29T08:00:00Z`; instrument `512480.SS` [M640]
- Market history: source `tencent-qfq-direct`; adjustment `qfq`; 640 bars from `2024-05-15T07:00:00Z` to `2026-12-29T07:00:00Z`

### Latest market bars

- [M636] trade date 2026-12-23 (raw UTC 2026-12-23T07:00:00Z): O 0.766 · H 0.775 · L 0.743 · C 0.746 · volume 12887681.0
- [M637] trade date 2026-12-24 (raw UTC 2026-12-24T07:00:00Z): O 0.748 · H 0.761 · L 0.741 · C 0.752 · volume 11361559.0
- [M638] trade date 2026-12-25 (raw UTC 2026-12-25T07:00:00Z): O 0.748 · H 0.756 · L 0.723 · C 0.728 · volume 11519413.0
- [M639] trade date 2026-12-28 (raw UTC 2026-12-28T07:00:00Z): O 0.723 · H 0.734 · L 0.714 · C 0.718 · volume 10149880.0
- [M640] trade date 2026-12-29 (raw UTC 2026-12-29T07:00:00Z): O 0.721 · H 0.738 · L 0.717 · C 0.725 · volume 9913497.0

### Indicators

- [I1] adjustment: qfq
- [I2] asOf: 2026-12-29T07:00:00Z
- [I3] atr14: 0.03328654
- [I4] bars: 640
- [I5] ma20: 0.7934
- [I6] ma200: 0.95194
- [I7] ma60: 0.79731667
- [I8] macd: -0.018481
- [I9] macdHistogram: -0.0096314
- [I10] macdSignal: -0.00884959
- [I11] realizedVolatility20: 32.35384528
- [I12] rsi14: 36.82306456

### Precomputed derived evidence

- [D1] recentWindowTradingDays: 8 trading_days · method `count_market_bars` · window `M633 → M640`
- [D2] recentWindowCloseChangePct: -9.82587065 percent · method `close_change_pct` · window `M633 → M640`
- [D3] latestCloseChangePct: 0.97493036 percent · method `close_change_pct` · window `M639 → M640`
- [D4] atrPctOfLatestClose: 4.5912469 percent · method `ratio_to_latest_close_pct` · window `M640`
- [D5] closeVsMa20Pct: -8.62112428 percent · method `close_vs_moving_average_pct` · window `M640`
- [D6] closeVsMa60Pct: -9.07000602 percent · method `close_vs_moving_average_pct` · window `M640`
- [D7] strictMovingAverageAlignment: bearish categorical · method `deterministic_comparison` · window `M640`
- [D8] rsiOversoldThreshold: 30 rsi_points · method `configured_technical_convention` · window `I12`
- [D9] rsiMidlineThreshold: 50 rsi_points · method `configured_technical_convention` · window `I12`
- [D10] rsiOverboughtThreshold: 70 rsi_points · method `configured_technical_convention` · window `I12`

### Sources

- [S1] tencent-qfq-direct · as of 2026-12-29T07:00:00Z · tier evidence

官方新闻获取失败，无法据此判断是否有相关新闻或公司行动。

### Integrity

- [M640] warnings: NO_ELIGIBLE_OFFICIAL_NEWS_7D, OFFICIAL_NEWS_FAILED
- [M640] errors: none

## V. Portfolio Manager Decision

### Portfolio Manager
**Rating**: Underweight

**Executive Summary**: 过去8个交易日收盘价变化-9.82587065% [D2]。  
严格移动平均对齐为bearish [D7]。  
MACD值为-0.018481 [I8]。  
柱状图值为-0.0096314 [I9]。  
信号线值为-0.00884959 [I10]。  
RSI14值为36.82306456 [I12]，低于50中线 [D9]。  
这些技术指标指向短期弱势延续。

**Investment Thesis**: [D2]的8个交易日回调和[D7]的严格看跌对齐构成核心短期弱势证据。  
MACD负面区域[I8]至[I10]进一步确认此信号。  
建议逐步降低暴露以减轻短期波动，同时监控对齐状态是否转向。  
无反向证据表明趋势将逆转。