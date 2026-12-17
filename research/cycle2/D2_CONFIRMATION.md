# D2 confirmation decision

Recorded 2026-12-17 at 08:23 local time. The attended normal smoke completed with all four expected words. In the pilot, all three standalone default modules, the 9.4 default control and explicit bulk `.noftz` matched gradual underflow. The scalar global default and ALU FTZ matched the all-flushed model. The explicit scalar `.noftz` and plain ALU matched gradual underflow.

Run the already specified 16 distinct confirmation pairs, in a fresh guarded process, with the standalone modules loaded in reverse order. The primary comparison remains the three byte-identical module bodies with differing headers. For the inference, require agreement between the pilot and confirmation signatures and passed canaries, ALU checks, invariant controls and watchdog. No changes to the frozen experiment source or corpus are needed.

- `run.py` SHA-256 `a24657daa20b9d054e9c01acbab17d8b080fe3fd1c3dd746a9e0312802248807`
- `PROTOCOL.md` SHA-256 `56e0cef031eb1d50b6438760ee4034b6aa822c71f3ba5abd4f2a1a064773706a`
- Evidence [smoke](../../results/raw/cycle2/d2-smoke.json) and [pilot](../../results/raw/cycle2/d2-pilot.json)
