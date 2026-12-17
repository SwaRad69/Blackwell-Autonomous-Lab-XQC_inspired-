# Cycle 2 raw artifacts

Each governed launch writes a new watchdog file, a reset-observer file and a workload file under this directory. Prefixes connect the three records. Files under the first-cycle raw directory remain archival.

| Workload | Raw records |
| --- | --- |
| D2 smoke, pilot and distinct confirmation | `d2-smoke.json`, `d2-pilot.json`, `d2-confirm.json` |
| PDL graph smoke and exploratory pilot | `pdl-smoke.json`, `pdl-pilot.json` |
| Four frozen short-shape replications with other shapes as controls | `pdl-repeat-01.json` through `pdl-repeat-04.json` |
| Separately prespecified shape | `pdl-holdout-01.json` |
| Attended monitor-only checks | `watchdog-preflight-01.json`, `watchdog-preflight-02.json` and their reset-observer records |

## CPU reproduction

Run from the repository root. The analyzers print reconstructed results and retain full raw evidence. The original first-cycle host and watchdog are reused. No toolkit installation is required for these commands.

```powershell
python -I -B experiments/cycle2/reduction_semantics/run.py --self-test
python -I -B experiments/cycle2/reduction_review/verify.py --self-test
python -I -B experiments/cycle2/reduction_review/verify.py results/raw/cycle2/d2-smoke.json results/raw/cycle2/d2-pilot.json results/raw/cycle2/d2-confirm.json
python -I -B experiments/cycle2/pdl/run.py --mode cpu-check
python -I -B experiments/cycle2/pdl/confirm.py --cpu-check
python -I -B experiments/cycle2/summarize_pdl.py results/raw/cycle2
```

For hardware reproduction use the reviewed [supervision procedure](../../../experiments/watchdog/README.md) and fresh output names. The [D2 protocol](../../../experiments/cycle2/reduction_semantics/PROTOCOL.md), [PDL protocol](../../../experiments/cycle2/pdl/PROTOCOL.md), [PDL freeze](../../../research/cycle2/PDL_CONFIRMATION.md) and [holdout plan](../../../experiments/cycle2/pdl/HOLDOUT.md) provide exact arguments, versions, seeds and workload limits. All original workload scripts and PTX hashes are accounted for in the corresponding archives. [Derived records](../../derived/cycle2/) · [Technical report](../../../reports/cycle2/TECHNICAL_REPORT.md)
