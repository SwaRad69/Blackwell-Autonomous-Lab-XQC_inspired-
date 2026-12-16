# Independent CPU review of the sparse MMA probe

Run from the repository root.

```powershell
python -B experiments/sparse_mma_review/check_layout.py
```

The verifier loads the probe's fixture generator and packing functions and independently decodes their packed bytes in matrix-coordinate order. The decoder follows PTX ISA 9.2 Figures 79, 81, 83 and 120–122. It checks both allowed selectors, every active metadata nibble, and all A, B and C coordinates for the sparse, half-tile and applicable compacted operands. It computes exact products with integer units of 2⁻⁴⁸ and then compares them with the probe's exact reference. A synthetic output tile checks every output position in each of the six variants. [Dense layout specification](https://docs.nvidia.com/cuda/archive/13.2.0/parallel-thread-execution/index.html#warp-level-matrix-fragment-mma-16816-float) · [Sparse layout specification](https://docs.nvidia.com/cuda/archive/13.2.0/parallel-thread-execution/index.html#matrix-fragments-for-sparse-mma-m16n8k32-with-f16-and-bf16-types)

On 16 December 2026 the check passed for 5 smoke, 84 pilot and 98 confirmatory fixtures. There were 12 confirmatory pairs with the same selector and compacted operands but different legal masks, and 12 with the same A, B and C but different selectors. The command reports the probe SHA-256 for each check.

The paired mask treatment changes which physical positions contain the selected products while keeping the compacted sequence and selector fixed. The independent check supports the host layouts and exact mathematical comparisons. Driver acceptance, emitted machine instructions, accumulator behavior and hardware reproducibility require hardware evidence.
