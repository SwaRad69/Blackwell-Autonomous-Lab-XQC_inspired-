"""Watchdog-side membership and health checks for the separately contained worker."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import sys
import time
import uuid

from .monitor import MAX_SECONDS, NVIDIA_VENDOR_ID, ROOT, WindowsEvents, pci_address, report_path


class DeviceRemovalMonitor:
    def __init__(self, job_factory, pci_bus_id, report, *, deadline, startup_timeout=3.0,
                 event_factory=WindowsEvents):
        self.job_factory = job_factory
        self.event_factory = event_factory
        self.pci_bus_id = pci_address(pci_bus_id)
        self.report = report_path(report)
        self.deadline = deadline
        self.startup_timeout = startup_timeout
        self.identity = None
        self.ready_elapsed_s = None

    def __enter__(self):
        start = time.monotonic()
        remaining = self.deadline - start
        if not (0 < remaining <= MAX_SECONDS and 0 < self.startup_timeout <= MAX_SECONDS):
            raise ValueError("reset monitor startup or remaining wall budget is outside policy")
        if self.report.exists():
            raise FileExistsError("reset monitor requires a new report path")
        startup_deadline = min(self.deadline, start + self.startup_timeout)
        token = uuid.uuid4().hex
        worker = Path(__file__).with_name("monitor.py").resolve()
        command = [sys.executable, "-I", "-B", "-S", str(worker), "--token", token,
                   "--pci-bus-id", self.pci_bus_id, "--seconds", str(remaining),
                   "--report", str(self.report)]
        with ExitStack() as stack:
            self.events = self.event_factory()
            self.handles = stack.enter_context(self.events.named(token, create=True))
            self.job = stack.enter_context(self.job_factory())
            environment = dict(os.environ, CUDA_CACHE_DISABLE="1")
            stack.callback(self.job.stop)
            self.job.start_suspended(command, ROOT, environment=environment)
            if time.monotonic() >= startup_deadline:
                raise RuntimeError("reset monitor worker startup timed out before resume")
            stack.callback(self._ask_to_stop)
            self.job.resume()
            self._wait_for_ready(startup_deadline)
            self.identity = self._read_identity()
            if time.monotonic() >= startup_deadline:
                raise RuntimeError("reset monitor evidence exceeded its startup budget")
            self.check()
            self.ready_elapsed_s = time.monotonic() - start
            self.cleanup = stack.pop_all()
        return self

    def __exit__(self, *args):
        return self.cleanup.__exit__(*args)

    def _wait_for_ready(self, deadline):
        while time.monotonic() < deadline:
            code = self.job.exit_code()
            if code is not None:
                self._worker_failed(code)
            status = self.events.wait_any((self.handles["removed"], self.handles["ready"]), 20)
            if status == 0:
                raise RuntimeError("D3D11 adapter removal signaled during monitor startup")
            if status == 1 and time.monotonic() < deadline:
                return
        raise RuntimeError("reset monitor readiness timed out")

    def _read_identity(self):
        try:
            identity = json.loads(self.report.read_text(encoding="utf-8"))
        except ValueError as error:
            raise RuntimeError("invalid reset monitor readiness report") from error
        if not isinstance(identity, dict):
            raise RuntimeError("invalid reset monitor readiness report")
        cuda_luid = identity.get("cuda_luid_bytes", "")
        if (identity.get("status") != "ready" or identity.get("pci_bus_id") != self.pci_bus_id
                or identity.get("vendor_id") != NVIDIA_VENDOR_ID
                or not isinstance(cuda_luid, str) or not re.fullmatch(r"[0-9a-f]{16}", cuda_luid)
                or cuda_luid == "0000000000000000" or cuda_luid != identity.get("dxgi_luid_bytes")):
            raise RuntimeError("reset monitor did not confirm the selected NVIDIA adapter")
        return identity

    def _worker_failed(self, code):
        detail = ""
        if self.identity is None:
            try:
                report = json.loads(self.report.read_text(encoding="utf-8"))
                if report.get("status") == "startup-failed":
                    detail = ": " + str(report.get("reason", ""))
            except (OSError, ValueError, AttributeError):
                pass
        raise RuntimeError(f"reset monitor worker exited with code {code}{detail}")

    def check(self):
        if self.events.wait_any((self.handles["removed"],), 0) == 0:
            raise RuntimeError("D3D11 adapter removal signaled")
        code = self.job.exit_code()
        if code is not None:
            self._worker_failed(code)
        if time.monotonic() >= self.deadline:
            raise RuntimeError("reset monitor reached its wall-time limit")

    def _ask_to_stop(self):
        if self.job.exit_code() is None:
            self.events.set(self.handles["stop"])
            grace_deadline = min(self.deadline, time.monotonic() + 0.1)
            while time.monotonic() < grace_deadline and self.job.exit_code() is None:
                time.sleep(0.01)
