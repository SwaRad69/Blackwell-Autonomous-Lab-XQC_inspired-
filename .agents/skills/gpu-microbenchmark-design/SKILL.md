---
name: gpu-microbenchmark-design
description: Design safe CUDA, PTX, library and memory-system microbenchmarks; use for hypotheses and implementation.
---

# gpu-microbenchmark-design

Start with a falsifiable question and plausible alternative explanations. Choose minimal isolated tests and supported interfaces; never modify hardware settings. Review prior benchmark code rather than redoing existing results. Record expected signature, controls, null case, correctness reference and abort conditions. Use bounds on launch dimensions, loops, allocations, wall time, repeated trials. Separate host overhead, initialization, GPU event timing and end-to-end latency. Account for compiler transformations; inspect generated code if available. Compare against vendor and suitable baselines. Design only until stage and safety gate allow execution. Save plan and commands under experiments/<id>/ before running.
