"""Validate native process containment and fail-closed telemetry with CPU fixtures."""

import contextlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from _thread import interrupt_main
from pathlib import Path

from watchdog import Plan, Sample, supervise
from windows import Job, _close, is_signaled, open_process_for_wait, unique_queue


HERE = Path(__file__).resolve().parent


def plan(directory, *, mode="sleep", seconds=2.6):
    args = [sys.executable, "-I", "-B", str(HERE / "dummy.py"), str(directory), mode, "0"]
    return Plan(args, HERE, seconds, 1, need_cpu=True)


def fixture(directory, fault=None):
    reads = 0

    def read():
        nonlocal reads
        reads += 1
        data = dict(source_time=f"{reads:06}", gpu_c=59, gpu_operating_margin_c=28, cpu_c=89,
                    free_mib=4000, total_mib=8000, sw_thermal=False, hw_thermal=False,
                    sw_thermal_us=7, hw_thermal_us=3, recovery_action="None",
                    gpu_util_pct=0, pstate="P8", graphics_mhz=205, memory_mhz=405,
                    power_w=3.5, ac=True, pci_bus_id="00000000:01:00.0")
        if fault:
            fault(reads, data, directory)
        return Sample(**data)

    return contextlib.nullcontext(read)


def run_injection(directory, phase, changes=None, error=None, pause=None):
    def inject(reads, data, _):
        triggered = reads == 2 if phase == "preflight" else (directory / "ready").exists()
        if triggered:
            if changes:
                data.update(changes)
            if error:
                raise error
            if isinstance(pause, float):
                time.sleep(pause)
            elif pause:
                pause.wait(5)

    records = {}
    started = time.monotonic()
    passed = supervise(plan(directory, seconds=5.3), fixture(directory, inject), records,
                       use_queue=False)
    return passed, records, time.monotonic() - started


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def assert_tree_gone(self, directory):
        for depth in range(3):
            pid = int((directory / f"pid{depth}").read_text(encoding="ascii"))
            try:
                handle = open_process_for_wait(pid)
            except OSError as error:
                # Windows gives ERROR_INVALID_PARAMETER for an absent PID.
                self.assertEqual(error.winerror, 87)
            else:
                try:
                    self.assertTrue(is_signaled(handle, 750))
                finally:
                    _close(handle)

    def test_timeout(self):
        records = {}
        self.assertFalse(supervise(plan(self.directory), fixture(self.directory), records,
                                   use_queue=False))
        self.assertEqual(records["reason"], "experiment wall-time limit reached")
        self.assertGreaterEqual(records["process_count"], 3)
        self.assertEqual(records["active_after_stop"], 0)
        self.assertLess(records["elapsed_s"], 5.2)
        self.assert_tree_gone(self.directory)
        print(f"timeout: {records['elapsed_s']:.3f}s including preflight, "
              f"cleanup {records['job_cleanup_s']:.3f}s", flush=True)

    def test_normal_exit(self):
        records = {}
        self.assertTrue(supervise(plan(self.directory, mode="complete"), fixture(self.directory),
                                  records, use_queue=False))
        self.assertEqual(records["outcome"], "completed")
        self.assertEqual(records["exit_code"], 0)
        self.assertGreaterEqual(records["process_count"], 1)
        self.assertEqual(records["active_after_stop"], 0)

    def test_root_failure_and_descendants(self):
        for mode, code, reason in [("failure", 9, "experiment process failed"),
                                   ("parent-exit", 0, "experiment exited with active descendants")]:
            with self.subTest(mode=mode):
                path = self.directory / mode
                path.mkdir()
                records = {}
                self.assertFalse(supervise(plan(path, mode=mode), fixture(path), records,
                                           use_queue=False))
                self.assertEqual(records["reason"], reason)
                self.assertEqual(records["exit_code"], code)
                self.assertGreaterEqual(records["process_count"], 3)
                self.assertEqual(records["active_after_stop"], 0)
                self.assert_tree_gone(path)

    def test_unassigned_process_cannot_run(self):
        launch = plan(self.directory, mode="complete")
        with Job() as job:
            with self.assertRaises(OSError):
                job.start_suspended(launch.command, launch.cwd, job_handle=-1)
            self.assertEqual(job.accounting().total, 0)
        self.assertFalse((self.directory / "pid0").exists())

    def test_concurrent_queue_refused(self):
        with unique_queue():
            records = {}
            self.assertFalse(supervise(plan(self.directory), fixture(self.directory), records))
            self.assertIn("another watchdog", records["reason"])
            self.assertFalse((self.directory / "pid0").exists())

    def test_supervisor_process_termination(self):
        child = subprocess.Popen([sys.executable, "-B", __file__,
                                  "--supervisor-child", str(self.directory)])
        handles = []
        try:
            deadline = time.monotonic() + 4.5
            while not (self.directory / "ready").exists():
                self.assertIsNone(child.poll())
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.02)
            pids = [int((self.directory / f"pid{i}").read_text(encoding="ascii"))
                    for i in range(3)]
            handles = [open_process_for_wait(pid) for pid in pids]
            self.assertFalse(any(is_signaled(handle) for handle in handles))
            started = time.monotonic()
            child.kill()
            child.wait(timeout=2)
            for handle in handles:
                self.assertTrue(is_signaled(handle, 1000))
            print(f"kill-on-close: {time.monotonic() - started:.3f}s", flush=True)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=2)
            for handle in handles:
                _close(handle)

    def test_bad_preflight_blocks_launch(self):
        cases = {
            "too-hot-to-start": ({"gpu_c": 61}, "above cooling limit"),
            "gpu-ceiling": ({"gpu_c": 80}, "GPU temperature ceiling"),
            "margin": ({"gpu_operating_margin_c": 0}, "GPU temperature ceiling"),
            "cpu-ceiling": ({"cpu_c": 90}, "CPU temperature ceiling"),
            "malformed": ({"cpu_c": float("nan")}, "CPU temperature sensor error"),
            "missing": ({"cpu_c": None}, "CPU temperature sensor error"),
            "ac-loss": ({"ac": False}, "AC power unavailable"),
            "old-timestamp": ({"source_time": "000001"}, "stale or out-of-order"),
        }
        for label, (changes, reason) in cases.items():
            with self.subTest(label=label):
                passed, records, _ = run_injection(self.directory, "preflight", changes)
                self.assertFalse(passed)
                self.assertIn(reason, records["reason"])
                self.assertIsNone(records["process_count"])
                self.assertFalse((self.directory / "pid0").exists())

    def test_alloc_bound_preflight(self):
        baseline = plan(self.directory)
        invalid = Plan(baseline.command, HERE, 3, 2801, True)
        records = {}
        self.assertFalse(supervise(invalid, fixture(self.directory), records, use_queue=False))
        self.assertIn("70% of free memory", records["reason"])
        self.assertFalse((self.directory / "pid0").exists())

    def test_runtime_telemetry_failures_kill_tree(self):
        faults = {
            "temperature": ({"gpu_c": 80}, None, None, "GPU temperature ceiling"),
            "cpu": ({"cpu_c": 90}, None, None, "CPU temperature ceiling"),
            "throttle": ({"hw_thermal": True}, None, None, "thermal throttling"),
            "counter": ({"sw_thermal_us": 8}, None, None, "thermal event counter changed"),
            "reset": ({"driver_event": True}, None, None, "GPU driver event"),
            "display": ({"display_instability": True}, None, None, "display instability"),
            "recovery": ({"recovery_action": "Reset"}, None, None, "recovery action"),
            "reader-failed": (None, OSError("reader disconnected"), None, "telemetry read failed"),
            "reader-hung": (None, None, threading.Event(), "missing or stale telemetry"),
            "reader-delayed": (None, None, 1.8, "missing or stale telemetry"),
            "sensor-stale": ({"source_time": "000001"}, None, None, "stale or out-of-order"),
            "memory-decline": ({"free_mib": 1199}, None, None, "memory declined beyond 70%"),
        }
        for label, (changes, error, pause, reason) in faults.items():
            with self.subTest(label=label):
                path = self.directory / label
                path.mkdir()
                try:
                    passed, records, elapsed = run_injection(path, "live", changes, error, pause)
                    self.assertFalse(passed)
                    self.assertIn(reason, records["reason"])
                    self.assertGreaterEqual(records["process_count"], 3)
                    self.assertEqual(records["active_after_stop"], 0)
                    self.assertLess(elapsed, 5.2)
                    self.assert_tree_gone(path)
                    print(f"{label}: {elapsed:.3f}s including preflight, "
                          f"cleanup {records['job_cleanup_s']:.3f}s", flush=True)
                finally:
                    if isinstance(pause, threading.Event):
                        pause.set()

    def test_operator_interrupt_kills_tree(self):
        def signal_operator(_reads, _values, directory):
            if (directory / "ready").exists():
                interrupt_main()

        records = {}
        self.assertFalse(supervise(plan(self.directory),
                                   fixture(self.directory, signal_operator), records,
                                   use_queue=False))
        self.assertEqual(records["reason"], "operator abort (Ctrl+C)")
        self.assertEqual(records["active_after_stop"], 0)
        self.assert_tree_gone(self.directory)

    def test_reset_monitor_blocks_launch_without_ready(self):
        def unavailable(pci_bus_id, deadline):
            self.assertEqual(pci_bus_id, "00000000:01:00.0")
            self.assertGreater(deadline, time.monotonic())
            raise OSError("mock reset monitor unavailable")

        records = {}
        self.assertFalse(supervise(plan(self.directory), fixture(self.directory), records,
                                   use_queue=False, reset_factory=unavailable))
        self.assertIn("reset monitor unavailable", records["reason"])
        self.assertFalse((self.directory / "pid0").exists())

    def test_reset_monitor_runtime_loss_kills_tree(self):
        class MockReset:
            identity = {"pci_bus_id": "00000000:01:00.0",
                        "cuda_luid_bytes": "9a00000100000000"}
            ready_elapsed_s = 0.01

            def check(self):
                if (directory / "ready").exists():
                    raise RuntimeError("mock device removal")

        directory = self.directory
        records = {}
        self.assertFalse(supervise(plan(directory), fixture(directory), records, use_queue=False,
                                   reset_factory=lambda *_: contextlib.nullcontext(MockReset())))
        self.assertIn("mock device removal", records["reason"])
        observed_luid = (directory / "adapter-luid").read_text(encoding="ascii")
        self.assertEqual(observed_luid, MockReset.identity["cuda_luid_bytes"])
        self.assertEqual(records["active_after_stop"], 0)
        self.assert_tree_gone(directory)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--supervisor-child"]:
        directory = Path(sys.argv[2])
        supervise(plan(directory, seconds=7), fixture(directory), {}, use_queue=False)
    else:
        unittest.main(verbosity=2)
