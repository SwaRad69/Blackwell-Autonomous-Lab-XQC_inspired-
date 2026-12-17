"""GPU-guarded CUDA Graph port experiment and CPU-only ABI/oracle checks."""

import argparse
from contextlib import ExitStack
import ctypes as ct
from dataclasses import dataclass
import hashlib
from itertools import product
import json
from pathlib import Path
import random
import struct
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cuda_driver import Cuda, create_artifact, device_ptr


HANDLE = ct.c_void_p
HANDLE_PTR = ct.POINTER(HANDLE)
U32 = ct.c_uint32
SIZE = ct.c_size_t
PORTS = {"complete": 0, "programmatic": 1, "launch_order": 2}
MAX_PRODUCERS = 208
MAX_CONSUMERS = 52
MAX_LOOP = 4096
BLOCK = 32
PRODUCER_SHARED = 32768
MARK = struct.Struct("<QQQQII")
MASK32 = (1 << 32) - 1


class Edge(ct.Structure):
    _fields_ = [
        ("from_port", ct.c_ubyte),
        ("to_port", ct.c_ubyte),
        ("dependency_type", ct.c_ubyte),
        ("reserved", ct.c_ubyte * 5),
    ]

    @classmethod
    def for_port(cls, port):
        value = PORTS[port]
        return cls(value, 0, int(value != 0))


class KernelParamsV1(ct.Structure):
    _fields_ = [
        ("func", HANDLE),
        ("grid_x", U32), ("grid_y", U32), ("grid_z", U32),
        ("block_x", U32), ("block_y", U32), ("block_z", U32),
        ("shared_bytes", U32),
        ("kernel_params", HANDLE_PTR),
        ("extra", HANDLE_PTR),
    ]


class InstantiateParams(ct.Structure):
    _fields_ = [
        ("flags", ct.c_uint64),
        ("upload_stream", HANDLE),
        ("error_node", HANDLE),
        ("result", ct.c_int),
    ]


@dataclass(frozen=True)
class Shape:
    name: str
    producers: int
    consumers: int
    first: int
    tail: int
    prefix: int

    def validate(self):
        if not (1 <= self.consumers <= min(MAX_CONSUMERS, self.producers)
                and 1 <= self.producers <= MAX_PRODUCERS
                and all(1 <= n <= MAX_LOOP for n in (self.first, self.tail, self.prefix))):
            raise ValueError("Shape exceeds PDL pilot bounds")


def ptx_text():
    template = Path(__file__).with_name("kernels.ptx").read_text(encoding="ascii")
    header, rest = template.split(".visible .entry PRODUCER_HEADER", 1)
    producer, consume = rest.split(".visible .entry consume", 1)
    sources = [
        ".visible .entry prod_plain" + producer.replace("TRIGGER_PLACEHOLDER", ""),
        ".visible .entry prod_trigger" + producer.replace(
            "TRIGGER_PLACEHOLDER", "griddepcontrol.launch_dependents;"),
        ".visible .entry consume" + consume,
    ]
    return header + "".join(sources)


def step_n(value, count):
    # Exponentiate an affine recurrence over the ring of unsigned 32-bit words.
    mul, add = 1664525, 1013904223
    while count:
        if count & 1:
            value = (mul * value + add) & MASK32
        add = (mul * add + add) & MASK32
        mul = (mul * mul) & MASK32
        count >>= 1
    return value


def check_records(producer, consumer, shape, seed, port):
    if len(producer) != shape.producers or len(consumer) != shape.consumers:
        raise RuntimeError("Missing producer or consumer records")
    producer_end = max(row[2] for row in producer)
    for ix, row in enumerate(producer):
        start, middle, end, last, expected, _smid = row
        correct = step_n(seed ^ ix, shape.first + shape.tail)
        if expected != correct or not 0 < start <= middle <= end == last < 2**64 - 1:
            raise RuntimeError(f"Invalid producer payload or timer at CTA {ix}")
    for ix, row in enumerate(consumer):
        start, pre_wait, after_wait, end, expected, _smid = row
        correct = step_n(seed ^ ix ^ 0xA5A5A5A5, shape.prefix) ^ producer[ix][4]
        if expected != correct or not 0 < start <= pre_wait <= after_wait <= end < 2**64 - 1:
            raise RuntimeError(f"Invalid consumer payload or timer at CTA {ix}")
        if after_wait < producer_end or (port == "complete" and start < producer_end):
            raise RuntimeError(f"Unexpected cross-grid timer order at consumer CTA {ix}")


def add_kernel(cuda, graph, function, grid, shared, args):
    pointers = (HANDLE * len(args))(*(ct.addressof(x) for x in args))
    params = KernelParamsV1(function, grid, 1, 1, BLOCK, 1, 1, shared, pointers, None)
    return cuda._scalar("cuGraphAddKernelNode", HANDLE,
                        (HANDLE, HANDLE_PTR, SIZE, ct.POINTER(KernelParamsV1)),
                        graph, None, 0, ct.byref(params))


def make_graph(cuda, stack, producer, consumer, shape, seed_ptr, producer_ptr, consumer_ptr, port):
    shape.validate()
    graph = cuda._scalar("cuGraphCreate", HANDLE, (U32,), 0)
    stack.callback(cuda._call, "cuGraphDestroy", (HANDLE,), graph)
    source = add_kernel(cuda, graph, producer, shape.producers, PRODUCER_SHARED,
                        (device_ptr(producer_ptr), device_ptr(seed_ptr),
                         U32(shape.first), U32(shape.tail)))
    target = add_kernel(cuda, graph, consumer, shape.consumers, 0,
                        (device_ptr(consumer_ptr), device_ptr(producer_ptr),
                         device_ptr(seed_ptr), U32(shape.prefix)))
    from_node, to_node = HANDLE(source), HANDLE(target)
    edge = Edge.for_port(port)
    args = (HANDLE, HANDLE_PTR, HANDLE_PTR, ct.POINTER(Edge))
    cuda._call("cuGraphAddDependencies_v2", (*args, SIZE),
               graph, ct.byref(from_node), ct.byref(to_node), ct.byref(edge), 1)
    checked_edge, checked_from, checked_to, count = Edge(), HANDLE(), HANDLE(), SIZE(1)
    cuda._call("cuGraphGetEdges_v2", (*args, ct.POINTER(SIZE)),
               graph, ct.byref(checked_from), ct.byref(checked_to), ct.byref(checked_edge),
               ct.byref(count))
    if (count.value != 1 or checked_from.value != source or checked_to.value != target
            or bytes(checked_edge) != bytes(edge)):
        raise RuntimeError("Read-back graph edge failed exact validation")
    params = InstantiateParams()
    executable = cuda._scalar("cuGraphInstantiateWithParams", HANDLE,
                              (HANDLE, ct.POINTER(InstantiateParams)),
                              graph, ct.byref(params))
    stack.callback(cuda._call, "cuGraphExecDestroy", (HANDLE,), executable)
    return executable


def run_trial(cuda, executable, shape, seed, seed_ptr, producer_ptr, consumer_ptr, port):
    psize, csize = shape.producers * MARK.size, shape.consumers * MARK.size
    cuda.write(seed_ptr, struct.pack("<I", seed))
    cuda.write(producer_ptr, b"\xff" * psize)
    cuda.write(consumer_ptr, b"\xff" * csize)
    started = time.perf_counter_ns()
    cuda._call("cuGraphLaunch", (HANDLE, HANDLE), executable, None)
    cuda.synchronize()
    host_span = time.perf_counter_ns() - started
    producer = list(MARK.iter_unpack(cuda.read(producer_ptr, psize)))
    consumer = list(MARK.iter_unpack(cuda.read(consumer_ptr, csize)))
    check_records(producer, consumer, shape, seed, port)
    first_producer = min(record[0] for record in producer)
    last_producer = max(record[2] for record in producer)
    first_consumer = min(record[0] for record in consumer)
    return {
        "seed": seed, "host_span_ns": host_span,
        "device_span_ticks": max(record[3] for record in consumer) - first_producer,
        "producer_start_spread_ticks": max(record[0] for record in producer) - first_producer,
        "producer_span_ticks": last_producer - first_producer,
        "observed_overlap_ticks": last_producer - first_consumer,
        "observed_before_last_trigger_mark_ticks": max(record[1] for record in producer) - first_consumer,
        "producer_rows": producer, "consumer_rows": consumer,
    }


def run(mode, seed, out):
    code = ptx_text()
    rng = random.Random(seed)
    result = {"mode": mode, "seed": seed, "ptx_sha256": hashlib.sha256(code.encode()).hexdigest(),
              "status": "incomplete", "trials": []}
    with create_artifact(out) as output:
        try:
            with Cuda() as cuda:
                result["device"] = cuda.info
                module = cuda.load(code)
                producers = [cuda.function(module, f"prod_{suffix}") for suffix in ("plain", "trigger")]
                consumer = cuda.function(module, "consume")
                occupancy = [
                    cuda._scalar("cuOccupancyMaxActiveBlocksPerMultiprocessor", ct.c_int,
                                 (HANDLE, ct.c_int, SIZE), fn, BLOCK, PRODUCER_SHARED)
                    for fn in producers
                ]
                sm = cuda.info["multiprocessor_count"]
                result["producer_max_blocks_per_sm"] = occupancy
                if occupancy[0] != occupancy[1] or not 1 <= occupancy[0] <= 4:
                    raise RuntimeError(f"Producer variants lack equal bounded occupancy: {occupancy}")
                if mode == "smoke":
                    shapes = [Shape("smoke", 4, 2, 128, 512, 192)]
                    rounds = 1
                else:
                    multi = 2 * sm * occupancy[0]
                    small = min(sm // 2, MAX_CONSUMERS)
                    shapes = [Shape("spare-long", small, small, 1536, 4096, 2048),
                              Shape("two-wave-short", multi, small, 64, 256, 512),
                              Shape("two-wave-long", multi, small, 1536, 4096, 2048)]
                    rounds = 6
                for shape in shapes:
                    shape.validate()
                result["shapes"] = [vars(shape) for shape in shapes]
                result["rounds"] = rounds
                allocated = (4, max(shape.producers for shape in shapes) * MARK.size,
                             max(shape.consumers for shape in shapes) * MARK.size)
                result["explicit_device_bytes"] = sum(allocated)
                seed_ptr, producer_ptr, consumer_ptr = (cuda.allocate(n) for n in allocated)
                conditions = list(product(PORTS, (False, True)))
                for shape in shapes:
                    with ExitStack() as graph_cleanup:
                        graphs = {
                            (port, trigger): make_graph(
                                cuda, graph_cleanup, producers[int(trigger)], consumer, shape,
                                seed_ptr, producer_ptr, consumer_ptr, port)
                            for port, trigger in conditions
                        }
                        for round_number in range(-1, rounds):
                            order = conditions.copy()
                            rng.shuffle(order)
                            fixture_seed = rng.getrandbits(32)
                            for port, trigger in order:
                                trial = run_trial(
                                    cuda, graphs[(port, trigger)], shape, fixture_seed,
                                    seed_ptr, producer_ptr, consumer_ptr, port)
                                trial.update(shape=shape.name, round=round_number,
                                             port=port, trigger=trigger)
                                result["trials"].append(trial)
            result["status"] = "passed"
        except Exception as exc:
            result.update(status="failed", error=str(exc))
            raise
        finally:
            json.dump(result, output, separators=(",", ":"), allow_nan=False)
            output.write("\n")


def cpu_check():
    if ct.sizeof(HANDLE) != 8:
        raise RuntimeError("The checked CUDA graph ABI requires a 64-bit process")
    assert (ct.sizeof(Edge), ct.sizeof(KernelParamsV1), ct.sizeof(InstantiateParams)) == (8, 56, 32)
    assert (KernelParamsV1.kernel_params.offset, KernelParamsV1.extra.offset) == (40, 48)
    assert bytes(Edge.for_port("complete")) == bytes(8)
    assert bytes(Edge.for_port("programmatic")) == bytes([1, 0, 1, 0, 0, 0, 0, 0])
    assert bytes(Edge.for_port("launch_order")) == bytes([2, 0, 1, 0, 0, 0, 0, 0])
    for value in (0, 1, 1234, MASK32):
        expected = value
        for n in range(200):
            assert step_n(value, n) == expected
            expected = (1664525 * expected + 1013904223) & MASK32
    shape = Shape("test", 1, 1, 4, 5, 6)
    shape.validate()
    seed = 1234
    pcheck = step_n(seed, 9)
    ccheck = step_n(seed ^ 0xA5A5A5A5, 6) ^ pcheck
    producers = [(10, 15, 35, 35, pcheck, 0)]
    consumers = [(20, 25, 40, 45, ccheck, 2)]
    check_records(producers, consumers, shape, seed, "launch_order")
    for port, corrupt_consumer in (
        ("complete", consumers),
        ("launch_order", [(20, 25, 40, 45, ccheck ^ 1, 2)]),
        ("launch_order", [(20, 25, 30, 45, ccheck, 2)]),
    ):
        try:
            check_records(producers, corrupt_consumer, shape, seed, port)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Validation accepted a corrupt or illegally early record")
    code = ptx_text()
    assert code.count(".visible .entry") == 3
    assert code.count("griddepcontrol.launch_dependents;") == 1
    assert code.count("griddepcontrol.wait;") == 1
    print("Win64 ABI, bounded shape, recurrence, synthetic graph ordering, and PTX expansion passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("cpu-check", "smoke", "pilot"), required=True)
    parser.add_argument("--seed", type=int, default=1205060)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.mode == "cpu-check":
        cpu_check()
    else:
        if args.out is None or not 0 <= args.seed < 2**32:
            parser.error("GPU modes require --out and a 32-bit unsigned seed")
        run(args.mode, args.seed, args.out)


if __name__ == "__main__":
    main()
