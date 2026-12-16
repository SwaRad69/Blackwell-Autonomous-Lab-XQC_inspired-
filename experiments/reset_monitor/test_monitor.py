"""CPU-only tests. No CUDA or D3D library is opened."""

from contextlib import contextmanager
import ctypes as ct
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from .adapter_monitor import DeviceRemovalMonitor
from .monitor import (AdapterDescription, Guid, Luid, ROOT, WindowsEvents, event_name, observe,
                      pci_address, report_path)


BDF = "0000:01:00.0"
REPORT = ROOT / "results" / "raw" / "mock-reset-monitor.json"
IDENTITY = {"status": "ready", "pci_bus_id": BDF, "vendor_id": 4318,
            "cuda_luid_bytes": "1234567890abcdef", "dxgi_luid_bytes": "1234567890abcdef"}


class MockAdapter:
    released = False

    @contextmanager
    def registered(self, bdf, removed):
        if bdf != BDF or removed != "removed":
            raise AssertionError("monitor bound the wrong input")
        try:
            yield IDENTITY
        finally:
            self.released = True


class MockEvents:
    def __init__(self, *active):
        self.active = set(active)
        self.after_ready = None
        self.closed = False

    @contextmanager
    def named(self, token, *, create):
        event_name(token, "ready")
        if not create:
            raise AssertionError("expected a watchdog-side created event set")
        try:
            yield {kind: kind for kind in ("ready", "removed", "stop")}
        finally:
            self.closed = True

    def wait_any(self, handles, timeout_ms):
        if timeout_ms > 0 and self.after_ready:
            self.active.add(self.after_ready)
        return next((i for i, value in enumerate(handles) if value in self.active), None)

    def set(self, handle):
        self.active.add(handle)


class MockJob:
    def __init__(self, events, code=None):
        self.events = events
        self.code = code
        self.started = False
        self.terminated = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def start_suspended(self, command, cwd, *, environment):
        if command[1:4] != ["-I", "-B", "-S"] or cwd != ROOT:
            raise AssertionError("worker isolation changed")
        if environment["CUDA_CACHE_DISABLE"] != "1":
            raise AssertionError("worker disk cache enabled")
        self.started = True

    def resume(self):
        if not self.started:
            raise AssertionError("resumed before enrollment")

    def exit_code(self):
        return 0 if "stop" in self.events.active else self.code

    def stop(self):
        self.terminated = True


class ResetMonitorTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Win32 named event API required")
    def test_synthetic_events_through_native_windows_handles(self):
        token = uuid4().hex
        parent, worker = WindowsEvents(), WindowsEvents()
        with parent.named(token, create=True) as owner:
            with worker.named(token, create=False) as reader:
                watched = (owner["removed"], owner["ready"])
                self.assertIsNone(parent.wait_any(watched, 0))
                worker.set(reader["ready"])
                self.assertEqual(parent.wait_any(watched, 20), 1)
                worker.set(reader["removed"])
                self.assertEqual(parent.wait_any(watched, 20), 0)
                parent.set(owner["stop"])
                self.assertEqual(worker.wait_any((reader["stop"],), 20), 0)

    def test_address_and_event_validation(self):
        self.assertEqual(pci_address("00000000:01:00.0"), BDF)
        self.assertEqual(pci_address("ABCD:05:1F.7"), "abcd:05:1f.7")
        for text in ("PCI:01:00.0", "0000:01:20.0", "0000:01:00.9", "01:00.0"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                pci_address(text)
        with self.assertRaises(ValueError):
            event_name("unexpected", "ready")
        with self.assertRaises(ValueError):
            report_path(ROOT / "state" / "outside-results.json")

    def test_windows_x64_structure_layout(self):
        if ct.sizeof(ct.c_void_p) == 8 and ct.sizeof(ct.c_wchar) == 2:
            self.assertEqual(ct.sizeof(Guid), 16)
            self.assertEqual(ct.sizeof(Luid), 8)
            self.assertEqual(AdapterDescription.luid.offset, 296)
            self.assertEqual(ct.sizeof(AdapterDescription), 304)

    def test_worker_never_signals_ready_if_already_removed(self):
        adapter = MockAdapter()
        events = MockEvents("removed")
        handles = {kind: kind for kind in ("ready", "removed", "stop")}
        with self.assertRaisesRegex(RuntimeError, "during startup"):
            observe(adapter, events, handles, BDF, time.monotonic() + 1, self.fail)
        self.assertNotIn("ready", events.active)
        self.assertTrue(adapter.released)

    def test_worker_distinguishes_remove_stop_and_lifetime(self):
        for signal, expected in (("removed", 125), ("stop", 0), (None, 124)):
            with self.subTest(signal=signal):
                adapter, events = MockAdapter(), MockEvents()
                handles = {kind: kind for kind in ("ready", "removed", "stop")}
                events.after_ready = signal
                evidence = []
                code = observe(adapter, events, handles, BDF, time.monotonic() + 1, evidence.append)
                self.assertEqual(code, expected)
                self.assertEqual(evidence, [IDENTITY])
                self.assertIn("ready", events.active)
                self.assertTrue(adapter.released)

    def supervisor(self, events, job):
        return DeviceRemovalMonitor(lambda: job, BDF, REPORT, deadline=time.monotonic() + 1,
                                    startup_timeout=0.025, event_factory=lambda: events)

    def test_supervisor_stops_on_device_removed(self):
        events = MockEvents("ready")
        job = MockJob(events)
        with patch.object(Path, "read_text", return_value=json.dumps(IDENTITY)):
            with self.supervisor(events, job) as supervisor:
                self.assertEqual(supervisor.identity, IDENTITY)
                supervisor.check()
                events.set("removed")
                with self.assertRaisesRegex(RuntimeError, "removal signaled"):
                    supervisor.check()
        self.assertTrue(job.terminated)
        self.assertTrue(events.closed)

    def test_supervisor_stops_on_monitor_death(self):
        events = MockEvents("ready")
        job = MockJob(events)
        with patch.object(Path, "read_text", return_value=json.dumps(IDENTITY)):
            with self.supervisor(events, job) as supervisor:
                job.code = 125
                with self.assertRaisesRegex(RuntimeError, "exited with code 125"):
                    supervisor.check()
        self.assertTrue(job.terminated)

    def test_supervisor_blocks_on_startup_failure(self):
        events = MockEvents()
        job = MockJob(events, code=125)
        failure = {"status": "startup-failed", "reason": "injected adapter error"}
        with patch.object(Path, "read_text", return_value=json.dumps(failure)):
            with self.assertRaisesRegex(RuntimeError, "injected adapter error"):
                with self.supervisor(events, job):
                    self.fail("startup failure allowed entry")
        self.assertTrue(job.terminated)

    def test_supervisor_blocks_on_identity_mismatch(self):
        events = MockEvents("ready")
        job = MockJob(events)
        mismatched = {**IDENTITY, "dxgi_luid_bytes": "1234567890abcdee"}
        with patch.object(Path, "read_text", return_value=json.dumps(mismatched)):
            with self.assertRaisesRegex(RuntimeError, "did not confirm"):
                with self.supervisor(events, job):
                    self.fail("mismatched adapter allowed entry")
        self.assertTrue(job.terminated)

    def test_supervisor_blocks_on_no_readiness(self):
        events = MockEvents()
        job = MockJob(events)
        with self.assertRaisesRegex(RuntimeError, "readiness timed out"):
            with self.supervisor(events, job):
                self.fail("missing readiness allowed entry")
        self.assertTrue(job.terminated)


if __name__ == "__main__":
    unittest.main()
