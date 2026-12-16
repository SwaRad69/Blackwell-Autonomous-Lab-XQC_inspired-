# M1 cache replay decisions

The pressure scan used the 32 MiB cache size reported by CUDA, a 1 MiB hot region and a 1,024-load pointer chase. The available pressure levels were zero, 24, 40 and 64 MiB. The original 40 MiB calibration and subsequent 64 MiB calibration showed roughly 548 cycles/load of separation between normal and last warm labeling. Zero and 24 MiB yielded near-zero separation. All checksum and chase endpoint controls passed. The 40 MiB level is the lowest observed effective pressure in this scan.

Before inspecting any replay output, validate 40 MiB in a new process using four blocks and seed 20261217. Require both a median `pressured_first - warm_reference` and a median `normal_no_replay - last_no_replay` of at least 100 cycles/load, with the same positive directions in at least three of four blocks. Retain 40 MiB if these sensitivity controls pass.

The primary within-block outcome is the default-operator interaction `(async_normal - async_last) - (ldg_normal - ldg_last)` in cycles/load, where normal and last are the initial warm priority. An interaction beyond ±25 cycles/load is practically distinct for this measurement, about 5% of the calibrated warm/cold span. Explicit normal and unchanged replay are diagnostic controls. Inspect jointly measured timer ticks per load and SM assignment for an alternative explanation. Treat one complete process as one replication unit. One exploratory replay block precedes any repeated sets. Read results only after a corresponding guard completed and retain raw data, including controls and incomplete blocks.

## Fresh replay runs

Frozen 2026-12-17 at 01:10 local time after observing one pilot block and before the runs below. The separate four-block calibration at 40 MiB passed, with median control span 545.247 and median tag effect 544.358 cycles/load. In the exploratory replay block the default interaction was close to zero. The explicit-normal interaction was about +63 cycles/load.

Run four fresh processes at 40 MiB pressure, each with four randomized blocks. Freeze both the original default endpoint and the explicit-normal interaction as an exploratory finding tested by replication. Require the same directional practical separation (over +25 cycles/load by process median) in all three 1 MiB replications for a reproducible positive explicit-normal effect in that region size. The separate 3 MiB run tests portability of the observation. A small default interaction in all processes supports similarity within sampled conditions. Statistical equivalence across arbitrary layouts or GPUs remains outside the design.

| Run | Seed | Hot KiB | Offset KiB |
| --- | ---: | ---: | ---: |
| `m1-replay-01` | 41001 | 1024 | 0 |
| `m1-replay-02` | 41002 | 1024 | 4 |
| `m1-replay-03` | 41003 | 1024 | 16 |
| `m1-replay-04` | 41004 | 3072 | 4 |
