# Multi-term sparse MMA boundary probe

This exploratory extension tests whether the agreement between sparse K32 and compact dense K16 in the [frozen two-term experiment](../sparse_mma/PROTOCOL.md) survives when all 16 retained products contribute. A disagreement on the same ordered products and exact reference is the primary outcome. The extension reuses the original packing, warp instructions and full output tiles.

## Corpus and comparisons

- Test six finite dyadic product families with mixed magnitudes and canceling terms. Each family has 16 nonzero products realized by normal FP16 factors, with an exact binary32 reference obtained by rational arithmetic over the encoded inputs. Some families also have a nonzero FP32 accumulator.
- For each family, cross four fixed product orders with two group masks and two legal metadata selectors. Reorder A and B together to preserve the product multiset and exact result. Change the mask while preserving compact product order. Change the selector while preserving values and active logical positions.
- Compare sparse with compact dense on all 96 numerical tiles by exact binary32 words, including the sign of zero. Compare both padded dense half orders and report absolute errors against the rational reference. Summarize within-axis word changes across 24 permutation groups, 48 mask groups and 48 selector groups. Use one tile as the observation unit. The 128 coordinates of each numerical tile repeat the same input calculation and provide a consistency check.
- Include four asymmetric exact mapping controls covering both selectors and common and row-varying masks. Check each valid final method and the low and high intermediate outputs. Reject incomplete or nonfinite output and require a successful independent watchdog report. Repeat any material disagreement in a fresh guarded process before extending that claim. Agreement supports equivalence for this corpus.

## Bounds and reproduction

The run uses two serialized launches of 50 one-warp blocks (32 threads per block), with no device loops. The two explicit device buffers total 704,000 bytes. CPU verification checks all fragments, all exact references and every expected product permutation. A synthetic check recovered a one-bit sparse mismatch and its three comparison groups, and rejected a nonfinite intermediate.

```powershell
python -I -B experiments/sparse_mma_extension/extension.py cpu-check
```

The coordinator reviews and launches the workload after the project's hardware gate passes. The 512 MiB watchdog declaration includes headroom for context and driver allocations. Use fresh file names for each run and retain the numerical, watchdog and reset-monitor records.

```powershell
$labPythonExe = (Get-Command python).Source
python -B -s -S experiments/watchdog/watchdog.py --supervised --seconds 20 --device-mib 512 `
    --reset-monitor d3d11 --reset-report results/raw/reset-monitor-c1-extension-01.json `
    --report results/raw/watchdog-c1-extension-01.json -- $labPythonExe -I -B `
    experiments/sparse_mma_extension/extension.py run --output results/raw/c1-extension-01.json
python -I -B experiments/sparse_mma_extension/extension.py analyze --input results/raw/c1-extension-01.json
```

The CPU-verified packed input SHA-256 is `d782304763ecd71d7783ce25026481949eb2d4c1dde1335291878c305e214389`. The reused PTX SHA-256 is `e2cbe5fbe2954bcfa52edca65dc9cce6c931102d87945de9ad6078c24fdc2572`.
