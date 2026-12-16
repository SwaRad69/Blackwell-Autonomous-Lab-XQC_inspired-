"""Exploratory C1 boundary corpus using the original sparse MMA PTX."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from itertools import product
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sparse_mma"))
from probe import (
    Case, INPUT_WORDS, K, LANES, M, MAX_CASES, N, OUTPUT_NAMES, OUTPUT_WORDS,
    check_packing, exact_matches, exact_output, f16, f32, f32_value, mapping_case,
    pack_case, ptx_text, unpack_output,
)


@dataclass(frozen=True)
class Family:
    name: str
    exponents: tuple
    default_mantissa: float
    edits: tuple
    accum: float
    exact: float


FAMILIES = (
    Family("single-tail", (16, 12, 8, 4, 0, -8, -16, -26),
           1.0, ((7, 1.5),), 0.0, 2.0 ** -27),
    Family("opposed-tails", (21, 15, 9, 3, -3, -9, -15, -24),
           1.0, ((6, 1.5), (15, 1.5)), 0.0, 2.0 ** -16 - 2.0 ** -25),
    Family("unit-minus-tail", (20, 14, 9, 3, 0, -9, -16, -24),
           1.0, ((4, 2.0), (15, 2.0)), 0.0, 1.0 - 2.0 ** -24),
    Family("large-canceled-by-c", (22, 16, 11, 5, -1, -8, -15, -25),
           1.0, ((0, 1.5), (15, 1.5)), -2.0 ** 21, -2.0 ** -26),
    Family("fractional-mantissas", (17, 11, 5, 1, -2, -8, -14, -22),
           1.5, ((7, 1.75),), 0.0, 2.0 ** -24),
    Family("nonmonotonic", (2, -20, 19, -8, 9, -26, 0, -16),
           1.0, ((1, 1.5), (2, 1.5), (15, 1.5)), -2.0 ** 18, 2.0 ** -21 - 2.0 ** -17),
)
ORDERS = {
    "identity": tuple(range(16)),
    "reverse": tuple(reversed(range(16))),
    "alternating": tuple(i + shift for i in range(8) for shift in (0, 8)),
    "mixed": (5, 13, 0, 11, 7, 14, 2, 10, 1, 8, 6, 12, 4, 15, 3, 9),
}
MASKS = ((0, 1), (1, 3))
METHODS = ("sparse", "compact", "lo_hi", "hi_lo")


def family_factors(family):
    edits = dict(family.edits)
    factors = []
    for i, exponent in enumerate(family.exponents * 2):
        a = math.ldexp(1.0 if i < 8 else -1.0, exponent // 2)
        b = math.ldexp(edits.get(i, family.default_mantissa), exponent - exponent // 2)
        factors.append((a, b))
    return factors


def make_case(family, order, mask, selector):
    factors = family_factors(family)
    a = [0.0] * K
    b = [0.0] * K
    for packed, i in enumerate(ORDERS[order]):
        group, rank = divmod(packed, 2)
        k = 4 * group + mask[rank]
        a[k], b[k] = factors[i]
    name = f"{family.name}/{order}/{mask[0]}{mask[1]}/{selector}"
    return Case(name, [a] * M, [[v] * N for v in b], [[family.accum] * N] * M,
                ((mask,) * (K // 4),) * M, selector)


def cases():
    controls = [mapping_case(selector, uniform) for selector, uniform in product((0, 1), (False, True))]
    extension = [make_case(*treatment) for treatment in product(FAMILIES, ORDERS, MASKS, (0, 1))]
    return sorted(controls + extension, key=lambda case: case.selector)


def case_reference(fixture):
    reference = exact_output(fixture)
    if not fixture.exact_control:
        return reference, {}
    controls = {name: reference for name in METHODS
                if name != "compact" or fixture.compact_k() is not None}
    controls["lo"] = exact_output(fixture, range(16))
    controls["hi"] = exact_output(fixture, range(16, 32))
    return reference, controls


def check():
    fixtures = cases()
    assert len(fixtures) == 100 <= MAX_CASES
    assert len(fixtures) == len({fixture.name for fixture in fixtures})
    keys = {family.name: family for family in FAMILIES}
    canonical = {}
    for family in FAMILIES:
        factors = family_factors(family)
        assert all(0 < (f16(x) & 0x7C00) < 0x7C00 for pair in factors for x in pair)
        canonical[family.name] = Counter(Fraction(a) * Fraction(b) for a, b in factors)
    for fixture in fixtures:
        check_packing(fixture, pack_case(fixture))
        reference, controls = case_reference(fixture)
        if controls:
            continue
        family, order, _, _ = fixture.name.split("/")
        assert reference == [f32(keys[family].exact)] * (M * N)
        selected = fixture.compact_k()
        assert len(selected) == 16
        left = fixture.a[0]
        right = fixture.b
        selected_products = [Fraction(left[k]) * Fraction(right[k][0]) for k in selected]
        assert Counter(selected_products) == canonical[family]
        factors = family_factors(keys[family])
        assert selected_products == [Fraction(factors[i][0]) * Fraction(factors[i][1])
                                     for i in ORDERS[order]]
        assert all(selected_products)
    assert all(sorted(order) == list(range(16)) for order in ORDERS.values())
    return {"tiles": len(fixtures), "mixed_tiles": len(fixtures) - 4,
            "buffer_bytes": LANES * 4 * (INPUT_WORDS + OUTPUT_WORDS) * len(fixtures)}


def validate_result(fixture, outputs, controls):
    names = set(OUTPUT_NAMES)
    if fixture.compact_k() is None:
        names.remove("compact")
    if set(outputs) != names:
        raise ValueError(f"{fixture.name}: unexpected output methods")
    if any(len(tile) != M * N or any(type(bits) is not int or not 0 <= bits < 2**32
                                   or bits & 0x7F800000 == 0x7F800000 for bits in tile)
           for tile in outputs.values()):
        raise ValueError(f"{fixture.name}: invalid or nonfinite output")
    if any(not exact_matches(outputs[name], exact) for name, exact in controls.items()):
        raise ValueError(f"{fixture.name}: exact mapping control failed")


def run(path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from cuda_driver import Cuda, create_artifact, device_ptr

    fixtures = cases()
    if len(fixtures) > MAX_CASES:
        raise ValueError("extension corpus exceeds approved tile count")
    ptx = ptx_text()
    data = b"".join(map(pack_case, fixtures))
    input_tile_bytes = LANES * INPUT_WORDS * 4
    output_tile_bytes = LANES * OUTPUT_WORDS * 4
    output_bytes = len(fixtures) * output_tile_bytes
    if len(data) + output_bytes >= 1024**2:
        raise ValueError("extension corpus exceeds allocation bound")
    report = {
        "protocol": "sparse-mma-extension-1",
        "device_allocation_bytes": len(data) + output_bytes,
        "ptx_sha256": sha256(ptx.encode("ascii")).hexdigest(),
        "packed_input_sha256": sha256(data).hexdigest(),
        "cases": [],
    }
    with create_artifact(path) as artifact:
        try:
            with Cuda() as cuda:
                report["device"] = cuda.info
                module = cuda.load(ptx)
                inp = cuda.allocate(len(data))
                out = cuda.allocate(output_bytes)
                cuda.write(inp, data)
                cuda.write(out, b"\xff" * output_bytes)
                start = 0
                for selector in (0, 1):
                    count = sum(fixture.selector == selector for fixture in fixtures)
                    fn = cuda.function(module, f"probe_{selector}")
                    args = (device_ptr(inp + start * input_tile_bytes),
                            device_ptr(out + start * output_tile_bytes))
                    cuda.launch(fn, count, LANES, args)
                    cuda.synchronize()
                    start += count
                observed = cuda.read(out, output_bytes)
            errors = []
            for i, fixture in enumerate(fixtures):
                reference, controls = case_reference(fixture)
                outputs = unpack_output(observed[i * output_tile_bytes:(i + 1) * output_tile_bytes])
                if fixture.compact_k() is None:
                    del outputs["compact"]
                report["cases"].append({"id": fixture.name, "exact_f32_bits": reference,
                                        "output_f32_bits": outputs})
                try:
                    validate_result(fixture, outputs, controls)
                except ValueError as error:
                    errors.append(str(error))
            report["passed"] = not errors
            report["errors"] = errors
        except Exception as error:
            report["passed"] = False
            report["errors"] = [str(error)]
            raise
        finally:
            json.dump(report, artifact, separators=(",", ":"), allow_nan=False)
            artifact.write("\n")
    return 0 if report["passed"] else 1


def summarize(report):
    fixtures = cases()
    if (report["protocol"] != "sparse-mma-extension-1" or not report["passed"]
            or report["ptx_sha256"] != sha256(ptx_text().encode("ascii")).hexdigest()
            or report["packed_input_sha256"] != sha256(b"".join(map(pack_case, fixtures))).hexdigest()):
        raise ValueError("run controls or protocol fingerprint failed")

    comparable = defaultdict(list)
    different = []
    nonuniform = []
    exact_counts = Counter()
    max_error = defaultdict(Fraction)
    mixed_tiles = 0
    for fixture, row in zip(fixtures, report["cases"], strict=True):
        reference, controls = case_reference(fixture)
        if row["id"] != fixture.name or row["exact_f32_bits"] != reference:
            raise ValueError(f"{fixture.name}: invalid report identity or reference")
        outputs = row["output_f32_bits"]
        validate_result(fixture, outputs, controls)
        if controls:
            continue
        mixed_tiles += 1
        if outputs["sparse"] != outputs["compact"]:
            different.append(fixture.name)
        if any(len(set(tile)) != 1 for tile in outputs.values()):
            nonuniform.append(fixture.name)
        for name in METHODS:
            actual = outputs[name]
            exact_counts[name] += exact_matches(actual, reference)
            max_error[name] = max(max_error[name], *(abs(Fraction(f32_value(a)) - Fraction(f32_value(b)))
                                                    for a, b in zip(actual, reference, strict=True)))
        family, order, mask, selector = fixture.name.split("/")
        for axis, key in (("permutation", (family, mask, selector)),
                          ("mask", (family, order, selector)),
                          ("selector", (family, order, mask))):
            comparable[(axis, key)].append(outputs)

    axis_summary = {}
    for axis in ("permutation", "mask", "selector"):
        groups = [(key, group) for (group_axis, key), group in comparable.items() if group_axis == axis]
        axis_summary[axis] = {
            "groups": len(groups),
            "different": {
                name: [list(key) for key, group in groups
                       if any(outputs[name] != group[0][name] for outputs in group[1:])]
                for name in METHODS
            },
        }
    return {
        "mixed_tiles": mixed_tiles, "exact_controls": len(fixtures) - mixed_tiles,
        "sparse_compact_disagreements": different, "numeric_exact_counts": dict(exact_counts),
        "maximum_absolute_error": {name: str(value) for name, value in max_error.items()},
        "nonuniform_repeated_output_tiles": nonuniform, "within_axis_differences": axis_summary,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("cpu-check", "run", "analyze"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--input", type=Path)
    args = parser.parse_args()
    if args.mode == "cpu-check":
        print(json.dumps(check(), sort_keys=True))
        return 0
    if args.mode == "run" and args.output is not None:
        return run(args.output)
    if args.mode == "analyze" and args.input is not None:
        print(json.dumps(summarize(json.loads(args.input.read_text(encoding="utf-8"))), indent=2))
        return 0
    parser.error("run requires --output and analyze requires --input")


if __name__ == "__main__":
    raise SystemExit(main())
