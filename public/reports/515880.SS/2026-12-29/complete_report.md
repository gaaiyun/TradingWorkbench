# Trading Analysis Report: 515880.SS

Generated: 2026-12-29T14:17:03.267783+00:00

Analysis status: `insufficient_evidence` · Audit status: `legacy_unverified`

Evidence as of: 2026-12-29T08:00:00Z · content hash: `ad492c6cfda9c9f785f0538d7cbc0e97d1645075964a0413470065570e530ae1`

Evidence claim validation: `failed` · FILTERED_UNSAFE_PUBLIC_CLAIM, INVALID_EVIDENCE_CITATION

## Evidence Snapshot

- Status `ok`; as of `2026-12-29T08:00:00Z`; instrument `515880.SS` [M640]
- Market history: source `tencent-qfq-direct`; adjustment `qfq`; 640 bars from `2024-05-15T07:00:00Z` to `2026-12-29T07:00:00Z`

### Latest market bars

- [M636] trade date 2026-12-23 (raw UTC 2026-12-23T07:00:00Z): O 0.393 · H 0.395 · L 0.373 · C 0.376 · volume 55950848.0
- [M637] trade date 2026-12-24 (raw UTC 2026-12-24T07:00:00Z): O 0.379 · H 0.383 · L 0.372 · C 0.378 · volume 37128899.0
- [M638] trade date 2026-12-25 (raw UTC 2026-12-25T07:00:00Z): O 0.377 · H 0.378 · L 0.362 · C 0.362 · volume 38393899.0
- [M639] trade date 2026-12-28 (raw UTC 2026-12-28T07:00:00Z): O 0.36 · H 0.375 · L 0.357 · C 0.368 · volume 40582388.0
- [M640] trade date 2026-12-29 (raw UTC 2026-12-29T07:00:00Z): O 0.37 · H 0.381 · L 0.368 · C 0.374 · volume 43259115.0

### Indicators

- [I1] adjustment: qfq
- [I2] asOf: 2026-12-29T07:00:00Z
- [I3] atr14: 0.02059271
- [I4] bars: 640
- [I5] ma20: 0.40545
- [I6] ma200: 0.61785
- [I7] ma60: 0.4435
- [I8] macd: -0.01548107
- [I9] macdHistogram: -0.00297194
- [I10] macdSignal: -0.01250913
- [I11] realizedVolatility20: 50.83734281
- [I12] rsi14: 39.78476382

### Precomputed derived evidence

- [D1] recentWindowTradingDays: 8 trading_days · method `count_market_bars` · window `M633 → M640`
- [D2] recentWindowCloseChangePct: -10.7398568 percent · method `close_change_pct` · window `M633 → M640`
- [D3] latestCloseChangePct: 1.63043478 percent · method `close_change_pct` · window `M639 → M640`
- [D4] atrPctOfLatestClose: 5.50607219 percent · method `ratio_to_latest_close_pct` · window `M640`
- [D5] closeVsMa20Pct: -7.75681342 percent · method `close_vs_moving_average_pct` · window `M640`
- [D6] closeVsMa60Pct: -15.67080045 percent · method `close_vs_moving_average_pct` · window `M640`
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

Validation errors: `FILTERED_UNSAFE_PUBLIC_CLAIM, INVALID_EVIDENCE_CITATION`