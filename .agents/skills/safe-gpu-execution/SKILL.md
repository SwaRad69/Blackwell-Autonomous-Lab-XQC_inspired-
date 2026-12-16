---
name: safe-gpu-execution
description: Gate, serialize and supervise local GPU experiments; use before every actual GPU launch.
---

# safe-gpu-execution

Apply AGENTS.md hardware policy without exception. Require stage 02, reviewed setup, stock configuration, measured telemetry and a tested independent watchdog. Coordinator schedules one process tree at a time. Verify current available VRAM, baseline temperature, sensor availability, no conflicting GPU process, timeout and cooling. Compile outside timing; run minimal correctness smoke test first, then bounded pilot only if safe. Preserve telemetry and output. Abort on any policy threshold, lost sensor, driver error, or instability. Stop if the watchdog cannot reliably terminate child processes. No unattended sustained tests or privilege escalation. Record reason for any skipped experiment. Never bypass the sandbox to get a measurement.
