# D2 FP32 asynchronous bulk reduction

## Question and decision rule

Does changing only the PTX language version of a plain shared-to-global `cp.reduce.async.bulk.add.f32` instruction change subnormal handling when the same RTX 5060 Laptop driver compiles it? PTX 9.3 describes the then-current implementation as flushing both subnormal inputs and outputs. PTX 9.4 introduces the explicit FP32 `.noftz` spelling and describes the plain spelling as equivalent to it. The 9.4 changelog lists the modifier and gives no separate compatibility rule for legacy source. The main result is the output-word comparison of three otherwise byte-identical modules with headers 8.7, 9.3, and 9.4. A separate 9.4 module repeats the default as a compilation-context control and tests the explicit spelling. [PTX 9.3 bulk reduction](https://docs.nvidia.com/cuda/archive/13.3.0/parallel-thread-execution/index.html#data-movement-and-conversion-instructions-cp-reduce-async-bulk) · [PTX 9.4 bulk reduction](https://docs.nvidia.com/cuda/archive/13.4.2/parallel-thread-execution/index.html#data-movement-and-conversion-instructions-cp-reduce-async-bulk) · [PTX 9.4 changes](https://docs.nvidia.com/cuda/archive/13.4.2/parallel-thread-execution/index.html#changes-in-ptx-isa-version-9-4)

| Observation | Interpretation within this driver and device |
| --- | --- |
| Legacy defaults flush, 9.4 default and explicit preserve | The language header crosses an effective semantic boundary. Report 8.7 and 9.3 separately if they disagree. |
| All defaults and explicit preserve | The current JIT/device preserves subnormals for both tested legacy modules as well as 9.4. No version-dependent effect is resolved. |
| Defaults flush, 9.4 explicit preserves | Explicit spelling changes the outcome. The observed 9.4 default differs from the cited description. |
| Other outcome or differences between standalone and control-module default | Preserve all words and inspect compilation context and which of the operand and result behaviors differ. An invalid ALU or invariant case invalidates the numerical comparison. |
| New PTX rejection | Preserve the JIT error and all earlier successes. Compilation rejection leaves the version comparison incomplete. |

Two ALU controls, `add.rn.f32` and `add.rn.ftz.f32`, must respectively preserve and flush. Scalar `red.global.add.f32` and its explicit `.noftz` spelling are additional memory-path comparisons. The 9.4 documentation keeps the FTZ behavior of plain global `red` and describes the explicit spelling as preserving subnormals. [ALU add](https://docs.nvidia.com/cuda/archive/13.4.2/parallel-thread-execution/index.html#floating-point-instructions-add) · [Scalar red](https://docs.nvidia.com/cuda/archive/13.4.2/parallel-thread-execution/index.html#parallel-synchronization-and-communication-instructions-red)

## Operands, correctness and bounds

One bulk operation performs exactly one addition per word. Swapping `0x00000001` and `0x00800000` discriminates source-operand and destination-operand denormals-as-zero (DAZ). The gradual and flushed inputs give normal sums in these cases, so result flushing cannot explain a change. Opposite normals `0x00800001` and `0x80800000` produce the smallest positive subnormal if results preserve and positive zero if they flush. The sign-reflected case tests negative result flushing. Additional pairs exercise normal ties, signed zeros, and two subnormal inputs crossing into the normal range. Predictions use exact integers in units of `2^-149`, ties-to-even encoding, and signed-zero handling. Each numerical cohort distinguishes all eight combinations of source DAZ, destination DAZ and result FTZ.

The normal-only smoke uses four cases and the 8.7 default. The pilot uses 16 fixed cases. A fresh confirmation process uses a second cohort of 16 different encoded operand pairs and reverses the primary module load order. Record all input and output words, model matches, source hashes, and device identity. Require invariant values to match in each method and verify both ALU controls. Compare the model signatures across the two cohorts, which have different raw operands.

The application allocates at most 192 explicit device bytes across two allocations. Each kernel is one CTA with one thread and no polling or inter-CTA dependence. A bulk arm stages up to 64 bytes in 16-byte-aligned CTA shared memory, publishes the generic writes with `fence.proxy.async.shared::cta`, then performs one inline reduction with full bulk commit/wait. Guard bytes and source immutability are verified after each launch. Scalar arms perform one update per word. Pilot and confirmation each have nine sequential one-thread launches. Execute only in separate validated watchdog processes. No dependency installs, driver or clock changes, or GPU timing are part of this test.

## Reproduction

Run the CPU check from the repository root.

```powershell
python -I -B experiments/cycle2/reduction_semantics/run.py --self-test
```

The coordinator uses these child arguments through the established watchdog and writes fresh telemetry and reset artifacts for each run.

```text
<absolute-python-exe> -I -B experiments/cycle2/reduction_semantics/run.py --mode smoke --output results/raw/cycle2/d2-smoke.json
<absolute-python-exe> -I -B experiments/cycle2/reduction_semantics/run.py --mode pilot --output results/raw/cycle2/d2-pilot.json
<absolute-python-exe> -I -B experiments/cycle2/reduction_semantics/run.py --mode confirm --output results/raw/cycle2/d2-confirm.json
```

The experiment establishes a PTX/driver/device compatibility observation. Physical placement and exact machine lowering remain open. Descriptor-backed tensor reductions use a separate instruction form and are outside this protocol.
