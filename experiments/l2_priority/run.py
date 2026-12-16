"""Run a bounded L2 retention pilot after the project's hardware gate."""

import argparse
import ctypes
import functools
import hashlib
import json
import os
import random
import struct
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

PILOT_DIRECTORY = Path(__file__).resolve().parent
sys.path.insert(0, str(PILOT_DIRECTORY))

from kernels import BLOCK, make_ptx


MIB = 1 << 20
RECORD_BYTES = 128
VECTOR_BYTES = 16
OUTPUT_FORMAT = struct.Struct("<QQII")
MAX_GRID = 256
MAX_SWEEP = 64 * MIB
PARTIAL_BYTES = BLOCK * MAX_GRID * 4
SUPPORTED_PRESSURE = (0, 3, 5, 8)


@dataclass(frozen=True)
class Trial:
    label: str
    warm_hint: str
    replay_path: str | None
    replay_hint: str | None
    pressure_bytes: int


@dataclass(frozen=True)
class Plan:
    hot_bytes: int
    hot_offset: int
    wash_bytes: int
    pressure_bytes: int
    probe_steps: int
    trials: tuple[Trial, ...]

    @property
    def allocated_bytes(self):
        return (self.hot_offset + self.hot_bytes + self.wash_bytes + self.pressure_bytes
                + 4 * PARTIAL_BYTES + OUTPUT_FORMAT.size)


def build_plan(profile, l2_bytes, pressure_quarters, hot_kib, offset_kib):
    if profile == "smoke":
        trials = tuple(Trial("smoke", warm_hint, path, replay_hint, 0)
                       for path in ("ldg", "async")
                       for warm_hint, replay_hint in (("normal", "default"),
                                                      ("last", "unchanged"),
                                                      ("first", "normal")))
        return Plan(128 << 10, 0, 0, 0, 128, trials)

    if type(l2_bytes) is not int or not 0 < l2_bytes <= MAX_SWEEP // 2:
        raise ValueError("runtime L2 size lies outside the reviewed sweep bound")
    quantum = VECTOR_BYTES * BLOCK
    max_pressure = (2 * l2_bytes // quantum) * quantum
    pressure = (l2_bytes * pressure_quarters // (4 * quantum)) * quantum
    if not max_pressure or pressure_quarters not in SUPPORTED_PRESSURE:
        raise ValueError("invalid cache pressure")
    controls = (
        Trial("warm_reference", "normal", None, None, 0),
        Trial("pressured_first", "first", None, None, max_pressure),
        Trial("normal_no_replay", "normal", None, None, pressure),
        Trial("last_no_replay", "last", None, None, pressure),
    )
    replay = tuple(Trial("replay", warm_hint, path, replay_hint, pressure)
                   for warm_hint in ("normal", "last")
                   for path in ("ldg", "async")
                   for replay_hint in ("default", "normal", "unchanged"))
    trials = controls + replay if profile == "replay" else controls
    return Plan(hot_kib << 10, offset_kib << 10, max_pressure, max_pressure, 1024, trials)


def make_hot_data(nbytes, seed, steps):
    records = nbytes // RECORD_BYTES
    if nbytes % RECORD_BYTES or not 0 < steps < records:
        raise ValueError("probe must visit fewer records than a complete cycle")
    order = list(range(records))
    random.Random(seed).shuffle(order)
    data = bytearray(random_bytes("hot", nbytes, seed))
    for address, next_address in zip(order, order[1:] + order[:1]):
        struct.pack_into("<I", data, address * RECORD_BYTES, next_address)
    return bytes(data), order[0], order[steps]


def random_bytes(label, nbytes, seed):
    return hashlib.shake_256(f"l2_priority:{label}:{seed}".encode("ascii")).digest(nbytes)


def checksum(data):
    return sum(memoryview(data).cast("I")) & 0xFFFFFFFF


def randomized_trials(plan, seed, blocks):
    rng = random.Random(f"l2_priority:order:{seed}")
    for block in range(blocks):
        trials = list(plan.trials)
        rng.shuffle(trials)
        for order, trial in enumerate(trials):
            yield block, order, trial


def emit(record, *, output=None):
    print(json.dumps(record, sort_keys=True, allow_nan=False), file=output, flush=True)


def allocate_inputs(cuda, plan, seed):
    hot, start, end = make_hot_data(plan.hot_bytes, seed, plan.probe_steps)
    hot_ptr = cuda.allocate(plan.hot_offset + len(hot)) + plan.hot_offset
    cuda.write(hot_ptr, hot)
    hot_sum = checksum(hot)
    del hot
    wash_ptr = pressure_ptr = 0
    pressure_sums = {}
    if plan.wash_bytes:
        wash_ptr = cuda.allocate(plan.wash_bytes)
        cuda.write(wash_ptr, random_bytes("wash", plan.wash_bytes, seed))
    if plan.pressure_bytes:
        pressure_ptr = cuda.allocate(plan.pressure_bytes)
        pressure = random_bytes("pressure", plan.pressure_bytes, seed)
        cuda.write(pressure_ptr, pressure)
        for nbytes in sorted({trial.pressure_bytes for trial in plan.trials} - {0}):
            pressure_sums[nbytes] = checksum(memoryview(pressure)[:nbytes])
    return hot_ptr, wash_ptr, pressure_ptr, hot_sum, pressure_sums, start, end


def execute(cuda, plan, seed, blocks, ptx, emit_record=emit):
    # These names are supplied by the shared Driver API shim without a toolkit.
    from cuda_driver import device_ptr

    u32 = ctypes.c_uint32
    module = cuda.load(ptx)
    functions = {f"ldg_{hint}" for hint in ("first", "normal", "last")}
    functions.update(f"{trial.replay_path}_{trial.replay_hint}"
                     for trial in plan.trials if trial.replay_path)
    kernels = {name: cuda.function(module, name) for name in sorted(functions | {"chase"})}
    hot, wash, pressure, hot_sum, pressure_sums, start_index, end_index = allocate_inputs(
        cuda, plan, seed)
    scratch = cuda.allocate(4 * PARTIAL_BYTES)
    probe_result = cuda.allocate(OUTPUT_FORMAT.size)

    def sweep(name, source, nbytes, index):
        if nbytes <= 0 or nbytes > MAX_SWEEP or nbytes % (VECTOR_BYTES * BLOCK):
            raise ValueError("sweep is outside reviewed bounds")
        vectors = nbytes // VECTOR_BYTES
        grid = min(MAX_GRID, vectors // BLOCK)
        destination = scratch + index * PARTIAL_BYTES
        cuda.launch(kernels[name], grid, BLOCK, (device_ptr(source), device_ptr(destination),
                                                 u32(vectors)))
        return destination, grid * BLOCK * 4

    for block, order, trial in randomized_trials(plan, seed, blocks):
        started = time.perf_counter()
        emit_record({"type": "trial_started", "block": block, "order": order, **asdict(trial)})
        if plan.wash_bytes:
            sweep("ldg_normal", hot, plan.hot_bytes, 0)
            sweep("ldg_normal", wash, plan.wash_bytes, 0)
        warm_output = sweep(f"ldg_{trial.warm_hint}", hot, plan.hot_bytes, 1)
        checks = [(warm_output, hot_sum)]
        if trial.replay_path:
            output = sweep(f"{trial.replay_path}_{trial.replay_hint}", hot, plan.hot_bytes, 2)
            checks.append((output, hot_sum))
        if trial.pressure_bytes:
            output = sweep("ldg_normal", pressure, trial.pressure_bytes, 3)
            checks.append((output, pressure_sums[trial.pressure_bytes]))
        cuda.launch(kernels["chase"], 1, 1, (device_ptr(hot), device_ptr(probe_result),
                                              u32(plan.hot_bytes // RECORD_BYTES),
                                              u32(plan.probe_steps), u32(start_index)))
        cuda.synchronize()
        cycles, timer_ticks, observed, smid = OUTPUT_FORMAT.unpack(cuda.read(
            probe_result, OUTPUT_FORMAT.size))
        observed_checks = [checksum(cuda.read(*result)) for result, _ in checks]
        expected_checks = [expected for _, expected in checks]
        correct = observed == end_index and cycles > 0 and observed_checks == expected_checks
        emit_record({"type": "trial", "block": block, "order": order, **asdict(trial),
                     "steps": plan.probe_steps, "cycles": cycles, "timer_ticks": timer_ticks,
                     "smid": smid, "observed_index": observed, "expected_index": end_index,
                     "observed_checks": observed_checks, "expected_checks": expected_checks,
                     "correct": correct, "host_wall_seconds": time.perf_counter() - started})
        if not correct:
            raise RuntimeError(f"trial checksum or probe failed at block {block}, order {order}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("smoke", "calibration", "replay"), default="smoke")
    parser.add_argument("--pressure-quarters", type=int, choices=SUPPORTED_PRESSURE, default=5)
    parser.add_argument("--hot-kib", type=int, choices=(1024, 3072), default=1024)
    parser.add_argument("--offset-kib", type=int, choices=(0, 4, 16), default=0)
    parser.add_argument("--blocks", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--seed", type=int, default=20261216)
    parser.add_argument("--dry-run", action="store_true", help="print CPU-only plan assuming 32 MiB L2")
    parser.add_argument("--out", help="new child JSONL artifact under results/raw for a supervised run")
    args = parser.parse_args()
    if not 0 <= args.seed < 1 << 64:
        parser.error("seed must be an unsigned 64-bit integer")
    if args.profile == "smoke" and args.blocks != 1:
        parser.error("smoke uses one randomized block")
    ptx = make_ptx()
    manifest = {"type": "manifest", "args": vars(args), "ptx_sha256": hashlib.sha256(
        ptx.encode("ascii")).hexdigest(), "python_version": sys.version.split()[0]}

    def get_plan(l2_bytes, emit_record):
        plan = build_plan(args.profile, l2_bytes, args.pressure_quarters, args.hot_kib,
                          args.offset_kib)
        emit_record(dict(manifest, l2_bytes=l2_bytes, plan=asdict(plan),
                         allocated_bytes=plan.allocated_bytes))
        return plan

    if args.dry_run:
        get_plan(32 * MIB, emit)
        return
    if os.environ.get("BLACKWELL_LAB_WATCHDOG") != "1":
        parser.error("hardware execution requires the project watchdog")
    if not args.out:
        parser.error("hardware execution requires a new --out artifact under results/raw")
    os.environ["CUDA_CACHE_DISABLE"] = "1"
    sys.path.insert(0, str(PILOT_DIRECTORY.parent))
    from cuda_driver import Cuda, create_artifact

    with create_artifact(args.out) as output:
        emit_record = functools.partial(emit, output=output)
        try:
            with Cuda() as cuda:
                manifest["device"] = cuda.info
                plan = get_plan(cuda.info["l2_bytes"], emit_record)
                if plan.allocated_bytes > cuda.info["device_allocation_limit_bytes"]:
                    raise RuntimeError("planned allocation exceeds live CUDA memory cap")
                execute(cuda, plan, args.seed, args.blocks, ptx, emit_record)
        except Exception as error:
            emit_record({"type": "error", "class": type(error).__name__, "detail": str(error)})
            raise


if __name__ == "__main__":
    main()
