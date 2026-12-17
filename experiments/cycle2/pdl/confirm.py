"""One held-out graph shape using the frozen pilot kernels and validation."""

import argparse
from contextlib import ExitStack
import ctypes as ct
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import (
    BLOCK, HANDLE, MARK, PORTS, PRODUCER_SHARED, Cuda, Shape, create_artifact,
    make_graph, ptx_text, run_trial,
)


def holdout_shape(sms, active_blocks_per_sm):
    standalone_wave = sms * active_blocks_per_sm
    shape = Shape("partial-second-wave-mixed-ratio", (3 * standalone_wave + 1) // 2,
                  sms // 2, 96, 320, 768)
    shape.validate()
    return shape


def execute(seed, out):
    rng = random.Random(seed)
    code = ptx_text()
    rounds = 6
    result = {"mode": "shape-holdout", "seed": seed, "rounds": rounds,
              "ptx_sha256": sha256(code.encode()).hexdigest(),
              "status": "incomplete", "trials": []}
    with create_artifact(out) as artifact:
        try:
            with Cuda() as cuda, ExitStack() as graph_cleanup:
                result["device"] = cuda.info
                module = cuda.load(code)
                producers = [cuda.function(module, "prod_plain"), cuda.function(module, "prod_trigger")]
                consumer = cuda.function(module, "consume")
                occupancy = [
                    cuda._scalar("cuOccupancyMaxActiveBlocksPerMultiprocessor", ct.c_int,
                                 (HANDLE, ct.c_int, ct.c_size_t), fn, BLOCK, PRODUCER_SHARED)
                    for fn in producers
                ]
                result["producer_max_blocks_per_sm"] = occupancy
                if occupancy[0] != occupancy[1] or not 1 <= occupancy[0] <= 4:
                    raise RuntimeError(f"Producer variants lack equal bounded occupancy: {occupancy}")
                shape = holdout_shape(cuda.info["multiprocessor_count"], occupancy[0])
                result["shapes"] = [vars(shape)]
                allocation_sizes = (4, shape.producers * MARK.size, shape.consumers * MARK.size)
                result["explicit_device_bytes"] = sum(allocation_sizes)
                seed_ptr, producer_ptr, consumer_ptr = (cuda.allocate(n) for n in allocation_sizes)
                conditions = list(product(PORTS, (False, True)))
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
                        trial.update(shape=shape.name, round=round_number, port=port, trigger=trigger)
                        result["trials"].append(trial)
            result["status"] = "passed"
        except Exception as error:
            result.update(status="failed", error=str(error))
            raise
        finally:
            json.dump(result, artifact, separators=(",", ":"), allow_nan=False)
            artifact.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=2300101)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--cpu-check", action="store_true")
    args = parser.parse_args()
    if args.cpu_check:
        shape = holdout_shape(26, 3)
        assert (shape.producers, shape.consumers, shape.first, shape.tail, shape.prefix) == (117, 13, 96, 320, 768)
        assert 4 + MARK.size * (shape.producers + shape.consumers) == 5204
        print("Holdout shape selection and exact allocation bound passed")
    elif args.out is None or not 0 <= args.seed < 2**32:
        parser.error("Live mode requires --out and a 32-bit unsigned seed")
    else:
        execute(args.seed, args.out)


if __name__ == "__main__":
    main()
