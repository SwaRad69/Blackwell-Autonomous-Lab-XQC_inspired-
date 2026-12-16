"""CPU fixtures for the L2 pilot's input and condition generation."""

import contextlib
import ctypes
import io
import json
import struct
import sys
import types
import unittest
from unittest.mock import patch

from kernels import BLOCK, make_ptx
from run import MIB, OUTPUT_FORMAT, RECORD_BYTES, build_plan, checksum, execute, make_hot_data
from run import randomized_trials


class CpuCuda:
    """Execute only the small kernel contracts on host buffers for the smoke fixture."""

    def __init__(self):
        self.allocations = {}
        self.launches = []

    def load(self, ptx):
        return ptx

    def function(self, ptx, name):
        if f".entry {name}(" not in ptx:
            raise ValueError(f"missing kernel {name}")
        return name

    def allocate(self, nbytes):
        address = (len(self.allocations) + 1) * MIB
        self.allocations[address] = bytearray(nbytes)
        return address

    def read(self, ptr, nbytes):
        address = ptr // MIB * MIB
        offset = ptr - address
        return bytes(self.allocations[address][offset:offset + nbytes])

    def write(self, ptr, data):
        address = ptr // MIB * MIB
        offset = ptr - address
        target = self.allocations[address]
        target[offset:offset + len(data)] = data

    def launch(self, name, grid, block, args):
        self.launches.append((name, grid, block))
        source, destination, *parameters = [arg.value for arg in args]
        if name == "chase":
            records, steps, index = parameters
            data = self.read(source, records * RECORD_BYTES)
            for _ in range(steps):
                index, = struct.unpack_from("<I", data, index * RECORD_BYTES)
            self.write(destination, OUTPUT_FORMAT.pack(steps * 100, steps * 17, index, 0))
            return
        vectors, = parameters
        payload = memoryview(self.read(source, vectors * 16)).cast("I")
        threads = grid * block
        partial = [0] * threads
        for index in range(vectors):
            owner = index % threads
            partial[owner] += sum(payload[index * 4:index * 4 + 4])
            partial[owner] &= 0xFFFFFFFF
        self.write(destination, struct.pack(f"<{threads}I", *partial))

    def synchronize(self):
        return None


class PilotTests(unittest.TestCase):
    def test_probe_cycle_and_checksum(self):
        data, first, expected = make_hot_data(128 * 1024, 91, 128)
        self.assertEqual((data, first, expected), make_hot_data(128 * 1024, 91, 128))
        visited = set()
        index = first
        for i in range(1024):
            if i == 128:
                self.assertEqual(index, expected)
            self.assertNotIn(index, visited)
            visited.add(index)
            index, = struct.unpack_from("<I", data, index * RECORD_BYTES)
        self.assertEqual(index, first)
        self.assertEqual(checksum(struct.pack("<II", 0xFFFFFFFF, 2)), 1)

    def test_pilot_plan_bounds_and_complete_blocks(self):
        plan = build_plan("replay", 32 * MIB, 5, 3072, 16)
        self.assertLess(plan.allocated_bytes, 132 * MIB)
        self.assertEqual(plan.wash_bytes, 64 * MIB)
        self.assertEqual(plan.trials[4].pressure_bytes, 40 * MIB)
        self.assertEqual(len(plan.trials), 16)
        trials = list(randomized_trials(plan, 12, 2))
        self.assertEqual(trials, list(randomized_trials(plan, 12, 2)))
        self.assertEqual({trial for block, _, trial in trials if block == 0}, set(plan.trials))
        self.assertEqual({trial for block, _, trial in trials if block == 1}, set(plan.trials))
        self.assertNotEqual([trial for block, _, trial in trials if block == 0],
                            [trial for block, _, trial in trials if block == 1])
        with self.assertRaises(ValueError):
            build_plan("calibration", 64 * MIB, 5, 1024, 0)

    def test_mock_smoke_validates_paths_and_results(self):
        plan = build_plan("smoke", 32 * MIB, 5, 1024, 0)
        cuda = CpuCuda()
        shim = types.SimpleNamespace(device_ptr=ctypes.c_uint64)
        output = io.StringIO()
        with patch.dict(sys.modules, {"cuda_driver": shim}), contextlib.redirect_stdout(output):
            execute(cuda, plan, 7, 1, make_ptx())
        records = [json.loads(line) for line in output.getvalue().splitlines()]
        results = [row for row in records if row["type"] == "trial"]
        self.assertEqual(len(results), 6)
        self.assertTrue(all(row["correct"] for row in results))
        self.assertEqual({row["replay_path"] for row in results}, {"async", "ldg"})
        self.assertTrue(all(1 <= grid <= 256 and block in (1, BLOCK)
                            for _, grid, block in cuda.launches))


if __name__ == "__main__":
    unittest.main()
