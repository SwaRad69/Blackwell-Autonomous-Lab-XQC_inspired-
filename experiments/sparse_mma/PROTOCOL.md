# Structured-sparse MMA numerical equivalence

On the RTX 5060 Laptop GPU, does a sparse FP16-input, FP32-output warp MMA reproduce the binary32 results of mathematically equivalent dense paths for finite cancellation probes? Dense controls preserve the original K positions in both execution orders, or preserve 16 selected products in a compact K16 tile for masks shared across rows. Exact rational arithmetic supplies a separate reference. [Evidence and prior art](../../research/discovery-compute.md).

Each block has one warp, reading host-packed fragments. It performs one ordered-metadata sparse K32 instruction, one compact dense K16 instruction, and both two-instruction dense chains, using each chain's first result as the C input to its second instruction. The two legal metadata selectors are encoded as immediates in two entry points. There are two serialized launches per process, with no GPU loops or timing. The driver JIT compiles PTX 8.7 for base SM120. [PTX ISA](https://docs.nvidia.com/cuda/archive/13.2.0/parallel-thread-execution/index.html) and [CUTLASS wrapper](https://github.com/NVIDIA/cutlass/blob/main/include/cutlass/arch/mma_sparse_sm80.h).

## Frozen datasets

The exact CPU reference sums the encoded FP16 products and FP32 C rationally. The cancellation cases use C=±1, a product ∓1, and a product whose magnitude is m×2^-p with the same sign as C. All tested nonzero FP16 inputs are normal. At retained A positions unused by the two probes, set B to zero. Compare binary32 words across every output coordinate. Keep the sign of zero in raw results and accept either zero sign for exact integer controls.

| Mode | Tiles | Device buffer bytes | Inputs |
| --- | ---: | ---: | --- |
| Smoke | 5 | 35,200 | Four asymmetric integer controls test both selectors with common and row-varying masks. One exact tiny-normal product checks all paths. |
| Pilot | 84 | 591,360 | Four asymmetric controls plus 80 cancellation cases. p=21,24,25,26,28, both orientations, within-half and cross-half placements, and reflected (0,1)/(2,3) position masks. |
| Confirm | 98 | 689,920 | Four asymmetric controls plus 94 distinct cancellation cases. Includes untouched p=22,23,27 and p=24,25 on new positions or masks, sign reflection, mixed common masks and m=3. A matched positive cross-half subset varies selector and mask independently at fixed compact positions. |

Run the smoke through the validated watchdog first. Every exact control must match. A fresh watchdog-managed process runs each later mode once, at the coordinator's direction and with a new raw output path after gate checks. Each model is evaluated on tiles where references disagree as well as the full corpus. The unit of evidence is the case tile. Its 128 outputs check coordinate consistency. Signed zeros are separately recoverable. An exact-control or nonfinite failure invalidates the run, including for arithmetic interpretation. A match is scoped to the tested vectors, and a difference does not uniquely identify an internal grouping or datapath. Dense predictions use the published model's 25 fractional bits and round-toward-zero output. [Xie et al., Table III and algorithm 7](https://arxiv.org/html/2511.10909v3).

## Reproduction

```powershell
python -I -B experiments/sparse_mma/probe.py cpu-check
python -I -B experiments/sparse_mma/probe.py print-ptx
python -I -B experiments/sparse_mma/analyze.py results/raw/<completed-run>.json
```

For live modes the watchdog child takes `python -I -B experiments/sparse_mma/probe.py <mode> --output results/raw/<fresh-name>.json` with the resolved executable and workspace paths. The coordinator verifies the hardware policy and caps before every launch. The raw report records SHA-256 hashes of generated PTX and packed operands, device data, exact-control and finite-result status and one row-major 128-word binary32 tile per method per case. The keys `lo` and `hi` represent first-instruction intermediates. The exact numeric controls validate these intermediate results separately. The final dense methods are `lo_hi` and `hi_lo`. Compact output is omitted for row-dependent masks. Use the checked-in generator revision to recreate inputs and retain failed raw results.
