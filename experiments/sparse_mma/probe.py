"""Bounded structured-sparse FP16 warp MMA probe and CPU validation."""

import argparse
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import struct
import sys


M, N, K = 16, 8, 32
LANES = 32
INPUT_WORDS = 31
OUTPUT_NAMES = ("sparse", "compact", "lo", "hi", "lo_hi", "hi_lo")
OUTPUT_WORDS = 4 * len(OUTPUT_NAMES)
MAX_CASES = 128
PAIRS = tuple(combinations(range(4), 2))


@dataclass
class Case:
    name: str
    a: list
    b: list
    c: list
    pairs: tuple
    selector: int = 0
    exact_control: bool = False

    def compact_k(self):
        if any(row != self.pairs[0] for row in self.pairs):
            return None
        return [4 * group + p for group, pair in enumerate(self.pairs[0]) for p in pair]


def f16(value):
    return struct.unpack("<H", struct.pack("<e", value))[0]


def f32(value):
    return struct.unpack("<I", struct.pack("<f", value))[0]


def f32_value(word):
    return struct.unpack("<f", struct.pack("<I", word))[0]


def mapping_case(selector, uniform):
    pairs = tuple(
        tuple(PAIRS[(row + 2 * group) % len(PAIRS)] for group in range(K // 4))
        for row in range(M)
    )
    if uniform:
        pairs = (pairs[0],) * M
    a = [
        [
            1 + (19 * r + 13 * k + 7 * r * k) % 31
            if k % 4 in pairs[r][k // 4]
            else 0
            for k in range(K)
        ]
        for r in range(M)
    ]
    b = [[(29 * k + 11 * c + 3 * k * c) % 61 - 30 for c in range(N)] for k in range(K)]
    c = [[8 * r + c for c in range(N)] for r in range(M)]
    return Case(f"mapping-{int(uniform)}-sel{selector}", a, b, c, pairs, selector, True)


def cancellation_case(mask, small, large, p, selector, sign=1, mantissa=1):
    if small == large or any(k % 4 not in mask for k in (small, large) if k is not None):
        raise ValueError("cancellation terms must occupy distinct selected positions")
    a_row = [int(k % 4 in mask) for k in range(K)]
    a_row[small] = sign * 2.0 ** -(p // 2)
    b_values = [0] * K
    b_values[small] = mantissa * 2.0 ** -(p - p // 2)
    if large is not None:
        a_row[large], b_values[large] = -sign, 1
    mask_id = "".join(map(str, mask))
    sign_id = "pos" if sign == 1 else "neg"
    name = f"mask{mask_id}-small{small}-large{large}-p{p}-{sign_id}-m{mantissa}-sel{selector}"
    return Case(
        name, [a_row] * M, [[value] * N for value in b_values],
        [[sign if large is not None else 0] * N] * M, ((mask,) * (K // 4),) * M,
        selector, large is None,
    )


def cases_for(mode):
    cases = [mapping_case(selector, uniform) for selector in (0, 1) for uniform in (False, True)]
    if mode == "smoke":
        return cases + [cancellation_case((0, 1), 0, None, 28, 0)]
    if mode == "pilot":
        for p in (21, 24, 25, 26, 28):
            for first, second in ((0, 5), (0, 17), (13, 28), (25, 28)):
                for small, large in ((first, second), (second, first)):
                    cases.append(cancellation_case((0, 1), small, large, p, 0))
                    cases.append(cancellation_case((2, 3), 31 - small, 31 - large, p, 1))
        return cases
    if mode != "confirm":
        raise ValueError(f"unknown mode {mode!r}")
    for p in (22, 23, 24, 25, 27):
        for first, second in ((4, 26), (6, 12)):
            for small, large in ((first, second), (second, first)):
                for sign in (1, -1):
                    cases.append(cancellation_case((0, 2), small, large, p, 0, sign))
                    cases.append(cancellation_case((1, 3), 31 - small, 31 - large, p, 1, sign))
    cases.extend(cancellation_case((0, 2), small, large, 25, 0, mantissa=3)
                 for small, large in ((4, 26), (26, 4)))
    for p in (24, 25, 27):
        for mask, selector in (((1, 3), 0), ((0, 2), 1)):
            first, second = 4 + mask[0], 24 + mask[1]
            for small, large in ((first, second), (second, first)):
                cases.append(cancellation_case(mask, small, large, p, selector))
    return cases


def exact_output(case, ks=range(K)):
    a = [[Fraction(struct.unpack("<e", struct.pack("<e", v))[0]) for v in row] for row in case.a]
    b = [[Fraction(struct.unpack("<e", struct.pack("<e", v))[0]) for v in row] for row in case.b]
    c = [[Fraction(f32_value(f32(v))) for v in row] for row in case.c]
    result = []
    for row in range(M):
        for col in range(N):
            value = c[row][col] + sum(a[row][k] * b[k][col] for k in ks)
            bits = f32(value)
            if Fraction(f32_value(bits)) != value:
                raise ValueError(f"{case.name}: exact answer outside binary32 oracle range")
            result.append(bits)
    return result


def pack_halves(low, high):
    return low | high << 16


def dense_fragment(a, b, ks, group, rank):
    a_registers = []
    for offset in (0, 8):
        low, high = ks[offset + 2 * rank:offset + 2 * rank + 2]
        for row in (group, group + 8):
            a_registers.append(pack_halves(a[row][low], a[row][high]))
    b_registers = [
        pack_halves(b[ks[offset + 2 * rank]][group], b[ks[offset + 2 * rank + 1]][group])
        for offset in (0, 8)
    ]
    return a_registers + b_registers


def metadata_word(case, group, rank):
    # Every candidate is a legal sorted pair, even for the two inactive lanes.
    word = 0x44444444
    if rank // 2 == case.selector:
        word = 0
        first_group = (rank % 2) * 4
        for i, row in enumerate((group, group + 8)):
            for slot, (low, high) in enumerate(case.pairs[row][first_group:first_group + 4]):
                word |= (low | high << 2) << (16 * i + 4 * slot)
    return word


def pack_case(case):
    a = [[f16(v) for v in row] for row in case.a]
    b = [[f16(v) for v in row] for row in case.b]
    compact = case.compact_k()
    data = []
    for lane in range(LANES):
        group, rank = divmod(lane, 4)
        data.extend(f32(case.c[row][col])
                    for row in (group, group + 8) for col in (2 * rank, 2 * rank + 1))
        for k_group in (rank, rank + 4):
            for row in (group, group + 8):
                low, high = case.pairs[row][k_group]
                data.append(pack_halves(a[row][4 * k_group + low], a[row][4 * k_group + high]))
        data.extend(pack_halves(b[k][group], b[k + 1][group])
                    for k in range(2 * rank, K, 8))
        data.append(metadata_word(case, group, rank))
        data.extend(dense_fragment(a, b, range(16), group, rank))
        data.extend(dense_fragment(a, b, range(16, 32), group, rank))
        data.extend(dense_fragment(a, b, compact, group, rank) if compact else [0] * 6)
    return struct.pack(f"<{len(data)}I", *data)


def ptx_text():
    params = ".param .u64 input, .param .u64 output"
    lines = [".version 8.7", ".target sm_120", ".address_size 64"]
    for selector in (0, 1):
        lines += [
            f".visible .entry probe_{selector}({params}) {{",
            ".reg .u32 %lane, %tile, %offset;",
            ".reg .u64 %input, %output, %address;",
            f".reg .b32 %x<{INPUT_WORDS}>;",
            ".reg .f32 %c<4>, %s<4>, %d<4>, %lo<4>, %hi<4>, %lh<4>, %hl<4>;",
            "ld.param.u64 %input, [input];",
            "ld.param.u64 %output, [output];",
            "mov.u32 %lane, %tid.x;",
            "mov.u32 %tile, %ctaid.x;",
            f"mad.lo.u32 %offset, %tile, {LANES}, %lane;",
            f"mul.wide.u32 %address, %offset, {INPUT_WORDS * 4};",
            "add.u64 %input, %input, %address;",
            f"mul.wide.u32 %address, %offset, {OUTPUT_WORDS * 4};",
            "add.u64 %output, %output, %address;",
        ]
        lines.extend(f"ld.global.f32 %c{i}, [%input+{4 * i}];" for i in range(4))
        lines.extend(f"ld.global.b32 %x{i}, [%input+{4 * i}];" for i in range(4, INPUT_WORDS))

        def regs(prefix, start, count):
            return "{" + ", ".join(f"%{prefix}{i}" for i in range(start, start + count)) + "}"

        lines.append(
            "mma.sp::ordered_metadata.sync.aligned.m16n8k32.row.col.f32.f16.f16.f32 "
            f"{regs('s', 0, 4)}, {regs('x', 4, 4)}, {regs('x', 8, 4)}, {regs('c', 0, 4)}, "
            f"%x12, {selector};"
        )
        for dest, base, accum in (("d", 25, "c"), ("lo", 13, "c"), ("hi", 19, "c"),
                                  ("lh", 19, "lo"), ("hl", 13, "hi")):
            lines.append(
                "mma.sync.aligned.m16n8k16.row.col.f32.f16.f16.f32 "
                f"{regs(dest, 0, 4)}, {regs('x', base, 4)}, {regs('x', base + 4, 2)}, "
                f"{regs(accum, 0, 4)};"
            )
        for j, prefix in enumerate(("s", "d", "lo", "hi", "lh", "hl")):
            lines.extend(f"st.global.f32 [%output+{4 * (4 * j + i)}], %{prefix}{i};" for i in range(4))
        lines.extend(("ret;", "}"))
    return "\n".join(lines) + "\n"


def unpack_output(data):
    result = {name: [None] * (M * N) for name in OUTPUT_NAMES}
    lane_fmt = struct.Struct(f"<{OUTPUT_WORDS}I")
    for lane, words in enumerate(lane_fmt.iter_unpack(data)):
        group, rank = divmod(lane, 4)
        slots = [row * N + col for row in (group, group + 8) for col in (2 * rank, 2 * rank + 1)]
        for j, name in enumerate(OUTPUT_NAMES):
            for i, slot in enumerate(slots):
                result[name][slot] = words[4 * j + i]
    return result


def check_packing(case, data):
    records = list(struct.iter_unpack(f"<{INPUT_WORDS}I", data))
    for row in range(M):
        for four in range(K // 4):
            meta_lane = 4 * (row % 8) + 2 * case.selector + four // 4
            meta = records[meta_lane][12] >> (16 * (row // 8) + 4 * (four % 4))
            selected = (meta & 3, (meta >> 2) & 3)
            assert selected == case.pairs[row][four]
            lane = 4 * (row % 8) + four % 4
            register = 4 + 2 * (four // 4) + row // 8
            word = records[lane][register]
            for i, offset in enumerate(selected):
                assert (word >> (16 * i)) & 0xFFFF == f16(case.a[row][four * 4 + offset])
            for dropped in set(range(4)) - set(selected):
                assert case.a[row][four * 4 + dropped] == 0
    for k in range(K):
        for col in range(N):
            lane = 4 * col + k % 8 // 2
            word = records[lane][8 + k // 8]
            assert (word >> (16 * (k % 2))) & 0xFFFF == f16(case.b[k][col])
    for row in range(M):
        for col in range(N):
            lane = 4 * (row % 8) + col // 2
            assert records[lane][2 * (row // 8) + col % 2] == f32(case.c[row][col])
    for base, positions in ((13, range(16)), (19, range(16, 32)), (25, case.compact_k())):
        if positions is None:
            assert all(record[base:base + 6] == (0,) * 6 for record in records)
            continue
        for i, k in enumerate(positions):
            for row in range(M):
                lane = 4 * (row % 8) + i % 8 // 2
                word = records[lane][base + 2 * (i // 8) + row // 8]
                assert (word >> (16 * (i % 2))) & 0xFFFF == f16(case.a[row][k])
            for col in range(N):
                lane = 4 * col + i % 8 // 2
                word = records[lane][base + 4 + i // 8]
                assert (word >> (16 * (i % 2))) & 0xFFFF == f16(case.b[k][col])


def self_test():
    summaries = {}
    for mode in ("smoke", "pilot", "confirm"):
        cases = cases_for(mode)
        assert len(cases) == len({case.name for case in cases}) <= MAX_CASES
        for case in cases:
            data = pack_case(case)
            assert len(data) == LANES * INPUT_WORDS * 4
            check_packing(case, data)
            reference = exact_output(case)
            if case.name.startswith("mapping"):
                assert len(set(reference)) > 100
                continue
            _, p_suffix = case.name.split("-p", 1)
            p, sign, mantissa, _ = p_suffix.split("-")
            exponent, sign_value, mantissa_value = int(p), (1 if sign == "pos" else -1), int(mantissa[1:])
            target = f32(sign_value * mantissa_value * 2.0 ** -exponent)
            assert reference == [target] * (M * N)
        summaries[mode] = len(cases)
    assert {case.name for case in cases_for("pilot")[4:]}.isdisjoint(
        case.name for case in cases_for("confirm")[4:]
    )
    pattern = []
    for lane in range(LANES):
        group, rank = divmod(lane, 4)
        matrix_slots = [group * N + 2 * rank, group * N + 2 * rank + 1,
                        (group + 8) * N + 2 * rank, (group + 8) * N + 2 * rank + 1]
        for index in range(len(OUTPUT_NAMES)):
            pattern.extend(index * 1000 + slot for slot in matrix_slots)
    decoded = unpack_output(struct.pack(f"<{len(pattern)}I", *pattern))
    for index, name in enumerate(OUTPUT_NAMES):
        assert decoded[name] == list(range(index * 1000, index * 1000 + M * N))
    ptx = ptx_text()
    assert ptx.count("mma.sp::ordered_metadata.sync") == 2
    assert ptx.count("mma.sync.aligned.m16n8k16") == 10
    return summaries


def exact_matches(output, expected):
    # Signed zeros remain in the raw data. Compare their numerical value in exact controls.
    return all(got == want or ((got | want) & 0x7FFFFFFF) == 0
               for got, want in zip(output, expected, strict=True))


def run_live(mode, output_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from cuda_driver import Cuda, create_artifact, device_ptr

    cases = sorted(cases_for(mode), key=lambda case: case.selector)
    if len(cases) > MAX_CASES:
        raise ValueError("too many experiment tiles")
    ptx = ptx_text()
    records = b"".join(pack_case(case) for case in cases)
    references = [exact_output(case) for case in cases]
    tile_input = INPUT_WORDS * LANES * 4
    tile_output = OUTPUT_WORDS * LANES * 4
    output_bytes = tile_output * len(cases)
    report = {
        "mode": mode, "device_allocation_bytes": len(records) + output_bytes,
        "ptx_sha256": sha256(ptx.encode("ascii")).hexdigest(),
        "packed_input_sha256": sha256(records).hexdigest(), "cases": [],
    }
    with create_artifact(output_path) as artifact:
        try:
            with Cuda() as cuda:
                report["device"] = cuda.info
                module = cuda.load(ptx)
                inp = cuda.allocate(len(records))
                out = cuda.allocate(output_bytes)
                cuda.write(inp, records)
                cuda.write(out, b"\xff" * output_bytes)
                first = 0
                for selector in (0, 1):
                    count = sum(case.selector == selector for case in cases)
                    fn = cuda.function(module, f"probe_{selector}")
                    args = (device_ptr(inp + first * tile_input), device_ptr(out + first * tile_output))
                    cuda.launch(fn, count, LANES, args)
                    cuda.synchronize()
                    first += count
                raw = cuda.read(out, output_bytes)
            for i, (case, expected) in enumerate(zip(cases, references, strict=True)):
                outputs = unpack_output(raw[i * tile_output:(i + 1) * tile_output])
                if case.compact_k() is None:
                    del outputs["compact"]
                control_passed = None
                if case.exact_control:
                    exact_controls = {name: expected for name in outputs}
                    exact_controls["lo"] = exact_output(case, range(16))
                    exact_controls["hi"] = exact_output(case, range(16, 32))
                    control_passed = all(exact_matches(outputs[key], reference)
                                         for key, reference in exact_controls.items())
                report["cases"].append({
                    "id": case.name, "selector": case.selector,
                    "exact_control_passed": control_passed, "expected_f32_bits": expected,
                    "output_f32_bits": outputs,
                    "finite": all((word & 0x7F800000) != 0x7F800000
                                  for values in outputs.values() for word in values),
                })
            report["passed"] = all(row["finite"] and row["exact_control_passed"] is not False
                                   for row in report["cases"])
        except Exception as error:
            report["error"] = str(error)
            report["passed"] = False
            raise
        finally:
            json.dump(report, artifact, separators=(",", ":"), allow_nan=False)
            artifact.write("\n")
    return 0 if report["passed"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("cpu-check", "print-ptx", "smoke", "pilot", "confirm"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.mode == "cpu-check":
        print(json.dumps(self_test(), sort_keys=True))
        return 0
    if args.mode == "print-ptx":
        print(ptx_text(), end="")
        return 0
    if args.output is None:
        parser.error("--output is required for live modes")
    return run_live(args.mode, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
