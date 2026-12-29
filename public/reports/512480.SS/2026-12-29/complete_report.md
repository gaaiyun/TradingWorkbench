# Trading Analysis Report: 512480.SS

Generated: 2026-12-29T14:21:32.369972+00:00

Analysis status: `insufficient_evidence` · Audit status: `legacy_unverified`

Evidence as of: 2026-12-29T08:00:00Z · content hash: `e5538357365d9fb608087b46b9678335ada85f5670922ee3b35d198f8e181bec`

Evidence claim validation: `failed` · FILTERED_UNSAFE_PUBLIC_CLAIM, UNSUPPORTED_DERIVED_NUMERIC_CLAIM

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

### Integrity

- [M640] warnings: NO_ELIGIBLE_OFFICIAL_NEWS_7D, OFFICIAL_NEWS_FAILED
- [M640] errors: none

## Research conclusion

**Not Rated**

The generated analysis did not pass the evidence claim gate, so the consolidated report intentionally withholds directional, allocation, and trading conclusions. Raw agent sections remain in the report subdirectories for audit only and must not be treated as verified output.

Validation errors: `FILTERED_UNSAFE_PUBLIC_CLAIM, UNSUPPORTED_DERIVED_NUMERIC_CLAIM`