# Independent bulk-reduction evidence check

This CPU-only verifier decodes the recorded words to exact rational values and searches adjacent finite binary32 encodings to round each sum. It independently models source input flushing, destination input flushing and result flushing. The experiment generator is used to identify the fixtures and regenerate PTX fingerprints. Its numerical oracle is separate.

```powershell
python -I -B experiments/cycle2/reduction_review/verify.py --self-test
python -I -B experiments/cycle2/reduction_review/verify.py results/raw/cycle2/d2-smoke.json results/raw/cycle2/d2-pilot.json results/raw/cycle2/d2-confirm.json
```

For each workload path the verifier reads the corresponding `watchdog-` and `reset-monitor-` siblings. It verifies clean completion, the current entry-point hash, each reconstructed PTX SHA-256, distinct starts, adapter identity, job bounds and retained telemetry before printing model matches and original record digests. It checks the archive in place and does not load a CUDA module.
