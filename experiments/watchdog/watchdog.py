"""Preflight and supervise a single bounded Windows GPU experiment."""

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time
from contextlib import ExitStack, nullcontext
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from windows import Job, ResetEvents, on_ac, unique_queue


ROOT = Path(__file__).resolve().parents[2]
MAX_SECONDS = 30
GPU_LIMIT = 80
CPU_LIMIT = 90
COOL_GPU_LIMIT = 60
SENSOR_TIMEOUT = 0.65
MAX_SAMPLE_AGE = 1.5
SAMPLE_INTERVAL = 0.35
CHECK_INTERVAL = 0.025
GPU_NAME = "NVIDIA GeForce RTX 5060 Laptop GPU"
SMI_FIELDS = (
    "timestamp", "uuid", "name", "pci.bus_id", "temperature.gpu", "temperature.gpu.tlimit",
    "memory.free", "memory.total", "clocks_event_reasons.sw_thermal_slowdown",
    "clocks_event_reasons.hw_thermal_slowdown",
    "clocks_event_reasons_counters.sw_thermal_slowdown",
    "clocks_event_reasons_counters.hw_thermal_slowdown", "gpu_recovery_action",
    "utilization.gpu", "pstate", "clocks.current.graphics",
    "clocks.current.memory", "power.draw",
)


class Abort(RuntimeError):
    pass


@dataclass(frozen=True)
class Sample:
    source_time: str
    gpu_c: int
    gpu_operating_margin_c: int
    free_mib: int
    total_mib: int
    sw_thermal: bool
    hw_thermal: bool
    sw_thermal_us: int
    hw_thermal_us: int
    recovery_action: str
    gpu_util_pct: int
    pstate: str
    graphics_mhz: int
    memory_mhz: int
    power_w: float
    ac: bool
    cpu_c: float | None = None
    driver_event: bool = False
    display_instability: bool = False
    pci_bus_id: str | None = None


def parse_smi(output):
    rows = list(csv.reader(output.splitlines(), skipinitialspace=True))
    if len(rows) != 1 or len(rows[0]) != len(SMI_FIELDS):
        raise ValueError("expected exactly one GPU and a complete telemetry row")
    vals = [item.strip() for item in rows[0]]
    (stamp, uuid, name, pci_bus_id, gpu_c, margin, free, total, sw, hw, sw_us, hw_us,
     recovery, utilization, pstate, graphics, memory, power) = vals
    queried = dt.datetime.strptime(stamp, "%Y/%m/%d %H:%M:%S.%f")
    if abs((dt.datetime.now() - queried).total_seconds()) > MAX_SAMPLE_AGE:
        raise ValueError("nvidia-smi returned an out-of-date timestamp")
    if name != GPU_NAME or not re.fullmatch(r"GPU-[a-fA-F0-9-]{36}", uuid):
        raise ValueError("unrecognized GPU identity")
    if not re.fullmatch(r"[0-9a-fA-F]{4,8}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]", pci_bus_id):
        raise ValueError("missing or invalid GPU PCI bus ID")
    if sw not in ("Active", "Not Active") or hw not in ("Active", "Not Active"):
        raise ValueError("thermal throttle flag unavailable")
    if not re.fullmatch(r"P\d+", pstate) or not recovery:
        raise ValueError("GPU performance state or recovery action unavailable")
    return uuid, Sample(
        stamp, int(gpu_c), int(margin), int(free), int(total),
        sw == "Active", hw == "Active", int(sw_us), int(hw_us), recovery,
        int(utilization), pstate, int(graphics), int(memory), float(power), on_ac(),
        pci_bus_id=pci_bus_id,
    )


class LiveSource:
    def __init__(self, cpu_sensor, *, system_events=True):
        self.cpu_sensor = cpu_sensor
        self.smi = Path(os.environ["SystemRoot"]) / "System32" / "nvidia-smi.exe"
        self.uuid = None
        self.event_monitor = ResetEvents() if system_events else None

    def __enter__(self):
        if self.event_monitor is not None:
            self.event_monitor.__enter__()
        return self

    def __exit__(self, *args):
        if self.event_monitor is not None:
            self.event_monitor.__exit__(*args)

    def __call__(self):
        if self.event_monitor is not None and self.event_monitor.check_pending():
            raise Abort("Windows reported a GPU driver event")
        result = subprocess.run(
            [str(self.smi), "--query-gpu=" + ",".join(SMI_FIELDS),
             "--format=csv,noheader,nounits"], capture_output=True, text=True,
            timeout=SENSOR_TIMEOUT, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        identity, sample = parse_smi(result.stdout)
        if self.uuid is not None and identity != self.uuid:
            raise Abort("GPU identity changed during observation")
        self.uuid = identity
        if self.cpu_sensor:
            result = subprocess.run(
                [self.cpu_sensor], capture_output=True, text=True, timeout=SENSOR_TIMEOUT,
                check=True, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            sample = replace(sample, cpu_c=float(result.stdout.strip()))
        return sample


def validate_sample(sample, baseline, previous, need_cpu, gpu_limit, cpu_limit):
    if sample.gpu_c < 0 or sample.gpu_c > 150:
        raise Abort("invalid GPU temperature")
    if sample.gpu_c >= gpu_limit or sample.gpu_operating_margin_c <= 0:
        raise Abort("GPU temperature ceiling reached")
    if need_cpu:
        if sample.cpu_c is None or not math.isfinite(sample.cpu_c) or not 0 <= sample.cpu_c <= 150:
            raise Abort("CPU temperature sensor error")
        if sample.cpu_c >= cpu_limit:
            raise Abort("CPU temperature ceiling reached")
    if sample.sw_thermal or sample.hw_thermal:
        raise Abort("GPU thermal throttling")
    if min(sample.sw_thermal_us, sample.hw_thermal_us) < 0:
        raise Abort("invalid GPU thermal event counter")
    if sample.driver_event or sample.recovery_action != "None":
        raise Abort("GPU driver event or recovery action")
    if sample.display_instability:
        raise Abort("display instability")
    if not sample.ac:
        raise Abort("AC power unavailable")
    if not (0 <= sample.free_mib <= sample.total_mib and sample.total_mib > 0
            and 0 <= sample.gpu_util_pct <= 100 and sample.graphics_mhz >= 0
            and sample.memory_mhz >= 0 and math.isfinite(sample.power_w) and sample.power_w >= 0):
        raise Abort("invalid GPU resource telemetry")
    if previous is not None and sample.source_time <= previous.source_time:
        raise Abort("stale or out-of-order sample")
    if baseline is not None:
        if baseline.total_mib != sample.total_mib:
            raise Abort("GPU memory capacity changed during observation")
        if (baseline.sw_thermal_us, baseline.hw_thermal_us) != (
                sample.sw_thermal_us, sample.hw_thermal_us):
            raise Abort("GPU thermal event counter changed")


class Telemetry:
    def __init__(self, source):
        self.source = source
        self.messages = queue.SimpleQueue()
        self.done = threading.Event()

    def __enter__(self):
        self.worker = threading.Thread(target=self.poll, name="watchdog-telemetry", daemon=True)
        self.worker.start()
        return self

    def __exit__(self, *_):
        self.done.set()
        self.worker.join(MAX_SAMPLE_AGE)

    def poll(self):
        try:
            with self.source as read:
                while not self.done.is_set():
                    started = time.monotonic()
                    self.messages.put((started, read(), None))
                    if self.done.wait(SAMPLE_INTERVAL):
                        return
        except Exception as error:
            self.messages.put((time.monotonic(), None, str(error)))

    def consume(self, after, samples):
        sample_time = after
        while True:
            try:
                measured, sample, error = self.messages.get_nowait()
            except queue.Empty:
                break
            if error is not None:
                raise Abort(f"telemetry read failed: {error}")
            if measured - sample_time > MAX_SAMPLE_AGE:
                raise Abort("late telemetry sample")
            samples.append(sample)
            sample_time = measured
        if time.monotonic() - sample_time > MAX_SAMPLE_AGE:
            raise Abort("missing or stale telemetry")
        return sample_time


def supervise(plan, source, records, *, use_queue=True, reset_factory=None):
    records.update(outcome="aborted", samples=[], process_count=None, exit_code=None)
    start = time.monotonic()
    queue_lock = unique_queue() if use_queue else nullcontext()
    try:
        with queue_lock, Telemetry(source) as monitor, ExitStack() as reset_scope:
            baseline = None
            previous = None
            reset = None
            sampled = time.monotonic()
            pending = []

            def health_check():
                nonlocal sampled, previous
                if reset is not None:
                    reset.check()
                sampled = monitor.consume(sampled, pending)
                for sample in pending:
                    values = asdict(sample)
                    records["samples"].append({
                        key: str(value) if isinstance(value, float) and not math.isfinite(value)
                        else value for key, value in values.items()
                    })
                    validate_sample(sample, baseline, previous, plan.need_cpu,
                                    plan.gpu_limit, plan.cpu_limit)
                    previous = sample
                    if baseline is not None:
                        if (10 * (baseline.free_mib - sample.free_mib)
                                > 7 * baseline.free_mib):
                            raise Abort("device free memory declined beyond 70% of preflight free memory")
                pending.clear()

            # Require multiple sequential, valid samples spanning at least two
            # poll intervals before any experiment process may start.
            while len(records["samples"]) < 3:
                health_check()
                if previous is not None:
                    if any(sample["gpu_c"] > COOL_GPU_LIMIT for sample in records["samples"]):
                        raise Abort("GPU above cooling limit at preflight")
                    if baseline is None:
                        baseline = previous
                time.sleep(CHECK_INTERVAL)
            baseline = previous
            if plan.device_mib * 10 > baseline.free_mib * 7:
                raise Abort("reviewed device allocation bound exceeds 70% of free memory")
            deadline = time.monotonic() + plan.seconds
            if reset_factory is not None:
                records["hardware_start_offset_s"] = round(time.monotonic() - start, 6)

                def record_hardware_end():
                    records["hardware_end_offset_s"] = round(time.monotonic() - start, 6)

                reset_scope.callback(record_hardware_end)
                reset = reset_scope.enter_context(reset_factory(baseline.pci_bus_id, deadline))
                records["reset_monitor_identity"] = reset.identity
                records["reset_monitor_ready_s"] = reset.ready_elapsed_s
                ready = time.monotonic()
                # Require a fresh sample after bounded, attended monitor startup.
                while sampled < ready:
                    if time.monotonic() >= deadline:
                        raise Abort("device removal monitor exhausted the hardware wall budget")
                    health_check()
                    time.sleep(CHECK_INTERVAL)
                if previous.gpu_c > COOL_GPU_LIMIT:
                    raise Abort("GPU above cooling limit after device monitor startup")
                baseline = previous
                if plan.device_mib * 10 > baseline.free_mib * 7:
                    raise Abort("allocation bound exceeds 70% of free memory after reset monitor startup")
            if not plan.command:
                records.update(outcome="device-monitor-preflight-complete"
                               if reset is not None else "preflight-complete")
                return True
            with Job() as job:
                try:
                    environment = dict(os.environ, CUDA_CACHE_DISABLE="1", BLACKWELL_LAB_WATCHDOG="1")
                    # Accept adapter identity only from the active monitor handshake.
                    environment.pop("BLACKWELL_LAB_ADAPTER_LUID", None)
                    if reset is not None:
                        adapter_luid = reset.identity.get("cuda_luid_bytes")
                        if adapter_luid:
                            environment["BLACKWELL_LAB_ADAPTER_LUID"] = adapter_luid
                    records["process_create_start_offset_s"] = round(time.monotonic() - start, 6)
                    if reset is None:
                        records["hardware_start_offset_s"] = records["process_create_start_offset_s"]
                    job.start_suspended(plan.command, plan.cwd, environment=environment)
                    health_check()
                    if time.monotonic() >= deadline:
                        raise Abort("startup escaped wall-time budget")
                    job.resume()
                    records["process_resume_offset_s"] = round(time.monotonic() - start, 6)
                    while True:
                        if time.monotonic() >= deadline:
                            raise Abort("experiment wall-time limit reached")
                        health_check()
                        code = job.exit_code()
                        if code is not None:
                            records["exit_code"] = code
                            records["root_exit_observed_offset_s"] = round(time.monotonic() - start, 6)
                            if code != 0:
                                raise Abort("experiment process failed")
                            if job.accounting().active:
                                raise Abort("experiment exited with active descendants")
                            break
                        time.sleep(CHECK_INTERVAL)
                finally:
                    stop_started = time.monotonic()
                    records["process_count"] = job.stop()
                    records["active_after_stop"] = job.accounting().active
                    records["job_cleanup_s"] = round(time.monotonic() - stop_started, 6)
                    records["job_exit_observed_offset_s"] = round(time.monotonic() - start, 6)
                    if reset is None:
                        records["hardware_end_offset_s"] = records["job_exit_observed_offset_s"]
            # Watch a further sample after termination for delayed driver events
            # and to observe the first post-job temperature.
            finished = time.monotonic()
            while sampled < finished:
                if reset is not None and time.monotonic() >= deadline:
                    raise Abort("no post-job telemetry within the hardware wall budget")
                health_check()
                time.sleep(CHECK_INTERVAL)
            records.update(outcome="completed")
            return True
    except KeyboardInterrupt:
        records.update(outcome="aborted", reason="operator abort (Ctrl+C)")
    except (OSError, RuntimeError, ValueError) as error:
        records.update(outcome="aborted", reason=str(error))
    finally:
        records["elapsed_s"] = round(time.monotonic() - start, 6)
    return False


@dataclass(frozen=True)
class Plan:
    command: list[str]
    cwd: Path
    seconds: float
    device_mib: int
    need_cpu: bool = False
    gpu_limit: int = GPU_LIMIT
    cpu_limit: int = CPU_LIMIT


def workspace_file(path):
    path = Path(path).resolve()
    if not path.is_relative_to(ROOT):
        raise argparse.ArgumentTypeError("path must resolve inside the research workspace")
    return path


def live_command(arguments):
    executable = Path(arguments[0]).resolve(strict=True)
    if executable == Path(sys.executable).resolve():
        if arguments[1:3] != ["-I", "-B"] or len(arguments) < 4:
            raise ValueError("the current Python executable requires -I -B and a workspace script")
        script = workspace_file(arguments[3])
        if not script.is_file() or script.suffix.lower() != ".py":
            raise ValueError("invalid workspace Python script")
        return [str(executable), "-I", "-B", str(script), *arguments[4:]]
    if not executable.is_relative_to(ROOT) or executable.suffix.lower() != ".exe":
        raise ValueError("the experiment executable must be a workspace .exe or current Python")
    return [str(executable), *arguments[1:]]


def entrypoint_identity(command):
    program = Path(command[0])
    python_entrypoint = program == Path(sys.executable).resolve()
    entrypoint = Path(command[3]) if python_entrypoint else program
    with entrypoint.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    return {
        "launcher": program.name,
        "entrypoint": entrypoint.relative_to(ROOT).as_posix(),
        "sha256": digest,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", action="store_true", help="observe hardware without any workload")
    parser.add_argument("--supervised", action="store_true",
                        help="attest attendance, stock settings, ventilation and no competing GPU jobs")
    parser.add_argument("--seconds", type=float, default=MAX_SECONDS)
    parser.add_argument("--device-mib", type=int, default=0)
    parser.add_argument("--report", type=workspace_file, required=True)
    parser.add_argument("--cpu-sensor", type=workspace_file, help="reviewed .exe reporting one Celsius value")
    parser.add_argument("--gpu-limit", type=int, default=GPU_LIMIT, help="documented lower device limit")
    parser.add_argument("--cpu-limit", type=int, default=CPU_LIMIT, help="documented lower CPU limit")
    parser.add_argument("--reset-monitor", choices=("system-events", "d3d11"), default="system-events")
    parser.add_argument("--reset-report", type=workspace_file, help="new JSON for the D3D11 monitor")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not (0 < args.seconds <= MAX_SECONDS and args.device_mib >= 0
            and 0 < args.gpu_limit <= GPU_LIMIT and 0 < args.cpu_limit <= CPU_LIMIT):
        parser.error("duration, memory declaration, or temperature ceiling outside initial limits")
    if args.preflight and command:
        parser.error("no experiment command is allowed during no-load preflight")
    if not args.preflight and (not command or not args.supervised or args.device_mib <= 0):
        parser.error("a GPU run requires a command, --supervised and a reviewed positive --device-mib")
    device_monitor = args.reset_monitor == "d3d11"
    if device_monitor and (not args.supervised or not args.reset_report):
        parser.error("D3D11 monitoring requires attended hardware verification and --reset-report")
    if args.reset_report and (not device_monitor or args.reset_report == args.report
                              or args.reset_report.exists() or args.reset_report.suffix != ".json"
                              or not args.reset_report.is_relative_to(ROOT / "results")):
        parser.error("--reset-report must name a new path under results with a .json suffix")
    sensor = args.cpu_sensor
    if sensor and (not sensor.is_file() or sensor.suffix.lower() != ".exe"):
        parser.error("CPU sensor must be a reviewed workspace .exe")
    try:
        command = live_command(command) if command else []
        identity = entrypoint_identity(command) if command else None
    except (ValueError, OSError, argparse.ArgumentTypeError) as error:
        parser.error(str(error))
    records = {
        "started_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "monotonic_clock_resolution_s": time.get_clock_info("monotonic").resolution,
        "mode": "preflight" if args.preflight else "supervised-gpu",
        "reset_monitor": args.reset_monitor,
        "wall_time_limit_s": args.seconds, "allocation_declared_mib": args.device_mib,
        "gpu_limit_c": args.gpu_limit, "cpu_limit_c": args.cpu_limit if sensor else None,
        "entrypoint_identity": identity,
    }
    plan = Plan(command, ROOT, args.seconds, args.device_mib, bool(sensor),
                args.gpu_limit, args.cpu_limit)
    reset_factory = None
    if device_monitor:
        sys.path.insert(0, str(ROOT))
        try:
            from experiments.reset_monitor.adapter_monitor import DeviceRemovalMonitor
        except ImportError as error:
            parser.error(f"cannot load D3D11 reset monitor: {error}")

        def reset_factory(pci_bus_id, deadline):
            return DeviceRemovalMonitor(Job, pci_bus_id, args.reset_report, deadline=deadline)

    try:
        with args.report.open("x", encoding="utf-8") as report:
            source = LiveSource(str(sensor) if sensor else None, system_events=not device_monitor)
            succeeded = supervise(plan, source, records, reset_factory=reset_factory)
            json.dump(records, report, indent=2, allow_nan=False)
            report.write("\n")
    except OSError as error:
        parser.error(str(error))
    print(records["outcome"], records.get("reason", ""))
    return 0 if succeeded else 125


if __name__ == "__main__":
    sys.exit(main())
