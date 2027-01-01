# Synthetic Telemetry Pipeline — Performance Benchmark

- **Generated (UTC)**: `2027-01-01T08:41:35.674953+00:00`
- **Measurement method**: Wall-clock `time.perf_counter()` + Python `tracemalloc` peak memory
- **Scope**: Isolated synthetic pipeline (`normal_baseline` + `sudden_latency_spike`, CSV/Parquet export)

| Tier | Duration (s) | RPS | Total Raw Records | Total Time (s) | Prep (s) | Corr (s) | Peak RAM (MB) | Records/sec (Overall) | Records/sec (Prep) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `small` | 20 | 4 | 1,515 | 0.833 | 0.188 | 0.381 | 3.82 | 1,818.7 | 8,045.7 |
| `medium` | 60 | 6 | 6,459 | 1.520 | 0.521 | 0.431 | 4.12 | 4,249.9 | 12,399.7 |
| `large` | 120 | 8 | 16,743 | 3.143 | 1.412 | 0.476 | 10.87 | 5,326.9 | 11,857.6 |
| `xlarge` | 180 | 10 | 30,857 | 5.085 | 2.239 | 0.604 | 19.19 | 6,068.1 | 13,781.6 |

## Observations

- Peak memory scales modestly with record count because JSONL/CSV rows are validated sequentially before Arrow/Parquet zstd export.
- All tiers achieved `reconciled=True` (zero silently dropped records).
- For very large streams (>1M synthetic records), use `--no-json-windows` and rely on Parquet/CSV outputs.
