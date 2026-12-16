# Research evidence

[Technical report](../reports/TECHNICAL_REPORT.md) · [Independent verification](../reports/verification.md) · [Autonomy report](../reports/AUTONOMY_REPORT.md)

## Original observations

Each numerical file under `raw/` has a corresponding `watchdog-<run>.json` and `reset-monitor-<run>.json`. The watchdog records outcome, fresh telemetry, the workload interval where available and the cleanup census. The reset observer records adapter identity and readiness. The single-thread CUDA smoke is named `cuda-smoke-01.json` and pairs with `watchdog-smoke-01.json` and `reset-monitor-smoke-01.json`.

| Work | Raw filename group | Analysis |
| --- | --- | --- |
| Sparse metadata smoke, numerical pilot and two identical-input confirmations | `c1-smoke-01.json`, `c1-pilot-01.json`, `c1-confirm-01.json`, `c1-confirm-02.json` | `experiments/sparse_mma/analyze.py` and the independent `experiments/sparse_mma_review/check_raw.py` |
| Multi-term exploratory extension and repeat | `c1-extension-01.json`, `c1-extension-02.json` | `experiments/sparse_mma_extension/extension.py analyze` |
| Cache smoke, pressure scan, replay pilot and four fresh replay runs | `m1-smoke-01.jsonl`, `m1-cal-*.jsonl`, `m1-replay-*.jsonl` | `experiments/l2_priority/analyze.py` |

The [restricted preflight](../experiments/watchdog/preflight-restricted.json) records the earlier reset-feed failure, and `restricted-no-load-20261216.csv` records the original restricted-session telemetry. Frozen [sparse](../research/C1_CONFIRMATION_FREEZE.md) and [cache](../research/M1_REPLAY_FREEZE.md) decisions define confirmation and replay before those results were read.

## CPU-only analysis

Run from the repository root using Python 3.12. The commands print the same analysis used to produce `derived/`. The independent output is a text log with each run name followed by its JSON summary.

```powershell
python -I -B experiments/sparse_mma/probe.py cpu-check
python -I -B experiments/sparse_mma_review/check_layout.py
python -I -B experiments/sparse_mma_review/check_raw.py
python -I -B experiments/sparse_mma/analyze.py results/raw/c1-pilot-01.json
python -I -B experiments/sparse_mma/analyze.py results/raw/c1-confirm-01.json
python -I -B experiments/sparse_mma_extension/extension.py analyze --input results/raw/c1-extension-01.json
Get-FileHash results/raw/c1-confirm-0?.json,results/raw/c1-extension-0?.json
$labM1Files = @(Get-ChildItem -File results/raw/m1-*.jsonl | Sort-Object Name | Select-Object -ExpandProperty FullName)
python -I -B experiments/l2_priority/analyze.py @labM1Files
```

The [independent report](../reports/verification.md) ties fresh watchdog timestamps to the identical numerical artifacts. The cache analyzer validates the guard, adapter, trial schedule, correctness and timers before aggregating. The manifest hashes the actual workspace files including raw data, derived summaries and source. Its lines use standard SHA-256 file-list syntax with root-relative paths.

## Hardware reproduction

The [watchdog workflow](../experiments/watchdog/README.md) documents contained preflight, physical setup and live reset coverage. Use fresh artifact names. Each CUDA job used one guarded process, isolated Python startup, a 20-second declared limit and 512 MiB reviewed peak allowance including context headroom. The tracker measured cooling and free memory before each launch. The CPU modes above are sufficient for an evidence audit.

```powershell
$labPythonExe = (Get-Command python).Source
python -B -s -S experiments/watchdog/watchdog.py --supervised --seconds 20 --device-mib 512 `
    --reset-monitor d3d11 --reset-report results/raw/reset-monitor-c1-confirm-new.json `
    --report results/raw/watchdog-c1-confirm-new.json -- $labPythonExe -I -B `
    experiments/sparse_mma/probe.py confirm --output results/raw/c1-confirm-new.json
```

For the extension, replace the child entry point with `experiments/sparse_mma_extension/extension.py run --output <new-json>`. For a cache run, use `experiments/l2_priority/run.py --profile <mode> --out <new-jsonl>` and the [frozen replay parameters](../research/M1_REPLAY_FREEZE.md). The replay pilot used seed 31217 and one block. The original sweep used seed 20261216, 1 MiB hot data and zero offset, with one block at 40 MiB and two each at 0, 24 and 64 MiB. The 40 MiB calibration repeat used four blocks and seed 20261217.
