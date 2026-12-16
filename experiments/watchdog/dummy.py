"""Bounded, CPU-only process-tree fixture for watchdog validation."""

import os
import subprocess
import sys
import time
from pathlib import Path


directory = Path(sys.argv[1])
mode = sys.argv[2]
level = int(sys.argv[3])
(directory / f"pid{level}").write_text(str(os.getpid()), encoding="ascii")
assert os.environ.get("CUDA_CACHE_DISABLE") == "1"
assert os.environ.get("BLACKWELL_LAB_WATCHDOG") == "1"
if level == 0:
    (directory / "adapter-luid").write_text(
        os.environ.get("BLACKWELL_LAB_ADAPTER_LUID", ""), encoding="ascii",
    )

if mode == "complete":
    time.sleep(0.08)
    sys.exit(0)

if level < 2:
    subprocess.Popen([
        sys.executable, "-I", "-B", __file__, str(directory), mode, str(level + 1),
    ])
else:
    (directory / "ready").touch()

if level == 0 and mode in ("failure", "parent-exit"):
    deadline = time.monotonic() + 3
    while not (directory / "ready").exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    time.sleep(0.1)
    sys.exit(9 if mode == "failure" else 0)
time.sleep(9)
