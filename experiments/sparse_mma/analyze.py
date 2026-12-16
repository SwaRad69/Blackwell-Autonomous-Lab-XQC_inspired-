"""Summarize sparse-MMA binary32 observations and dense-model agreement."""

import argparse
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from probe import M, N, OUTPUT_NAMES, cases_for, exact_output, f32, f32_value, pack_case, ptx_text


COMPARATORS = ("compact", "lo_hi", "hi_lo", "exact")
CASE_PATTERN = re.compile(
    r"mask([0-3])([0-3])-small(\d+)-large(\d+)-p(\d+)-(pos|neg)-m([13])-sel([01])"
)


def exponent(value):
    return value.numerator.bit_length() - value.denominator.bit_length()


def dense_evaluate(products, accum):
    terms = [*products, accum]
    quantum = Fraction(2) ** (max((exponent(x) for x in terms if x), default=0) - 25)
    value = sum(int(x / quantum) for x in terms) * quantum
    bits = f32(value)
    if abs(Fraction(f32_value(bits))) > abs(value):
        bits -= 1
    return bits


def dense_model(case):
    # For this corpus every nonzero product has at most two significand bits.
    # Multiplying by powers of two leaves the product exponent equal to the
    # exponent used by the published alignment algorithm.
    products = [Fraction(a) * Fraction(row[0]) for a, row in zip(case.a[0], case.b, strict=True)]
    low, high = products[:16], products[16:]
    initial = Fraction(case.c[0][0])
    lo, hi = dense_evaluate(low, initial), dense_evaluate(high, initial)
    return {
        "compact": dense_evaluate(products, initial), "lo": lo, "hi": hi,
        "lo_hi": dense_evaluate(high, Fraction(f32_value(lo))),
        "hi_lo": dense_evaluate(low, Fraction(f32_value(hi))),
    }


def bit_words(values):
    return (isinstance(values, list) and len(values) == M * N
            and all(type(value) is int and 0 <= value < 2**32 for value in values))


def only_zero_normalized(tile):
    return [0 if value == 0x80000000 else value for value in tile]


def summarize(report):
    mode = report["mode"]
    cases = sorted(cases_for(mode), key=lambda case: case.selector)
    if not report["passed"] or len(cases) != len(report["cases"]):
        raise ValueError("run failed or raw case count differs from the protocol")
    if report["ptx_sha256"] != sha256(ptx_text().encode("ascii")).hexdigest():
        raise ValueError("PTX fingerprint mismatch")
    if report["packed_input_sha256"] != sha256(b"".join(map(pack_case, cases))).hexdigest():
        raise ValueError("packed inputs differ from the protocol")

    all_counts = Counter()
    informative_counts = Counter()
    exact_controls = 0
    dense_model_failures = []
    nonuniform = []
    sparse_informative_cases = []
    matched_controls = defaultdict(list)
    for case, row in zip(cases, report["cases"], strict=True):
        names = set(OUTPUT_NAMES)
        if case.compact_k() is None:
            names.remove("compact")
        raw = row["output_f32_bits"]
        if (row["id"] != case.name or row["selector"] != case.selector or set(raw) != names
                or not all(bit_words(tile) for tile in raw.values())
                or row["expected_f32_bits"] != exact_output(case)
                or any(word & 0x7F800000 == 0x7F800000
                       for tile in raw.values() for word in tile)):
            raise ValueError(f"invalid raw evidence for {case.name}")
        values = dict(raw)
        reference = row["expected_f32_bits"]
        if case.exact_control:
            control_references = {name: reference for name in names}
            control_references["lo"] = exact_output(case, range(16))
            control_references["hi"] = exact_output(case, range(16, 32))
            if any(only_zero_normalized(values[name]) != only_zero_normalized(exact_tile)
                   for name, exact_tile in control_references.items()):
                raise ValueError(f"exact control disagrees with recomputed reference for {case.name}")
            exact_controls += 1
            continue

        if any(len(set(tile)) != 1 for tile in values.values()):
            nonuniform.append(case.name)
        expected_dense = dense_model(case)
        for method, expected in expected_dense.items():
            if any(word != expected for word in values[method]):
                dense_model_failures.append({"id": case.name, "method": method, "expected": expected})
        values["exact"] = reference
        matches = {method: values["sparse"] == values[method] for method in COMPARATORS}
        all_counts.update(method for method, match in matches.items() if match)
        if any(values[method] != reference for method in COMPARATORS):
            informative_counts.update(method for method, match in matches.items() if match)
            sparse_informative_cases.append({"id": case.name, "matches": matches})

        match = CASE_PATTERN.fullmatch(case.name)
        if match:
            mask0, mask1, small, large, p, sign, mantissa, selector = match.groups()
            mask = tuple(map(int, (mask0, mask1)))
            small, large = int(small), int(large)
            ranks = (2 * (small // 4) + mask.index(small % 4),
                     2 * (large // 4) + mask.index(large % 4))
            matched_controls[("selector", p, sign, mantissa, mask, ranks)].append(
                (selector, case.name, values["sparse"]))
            matched_controls[("mask", p, sign, mantissa, selector, ranks)].append(
                (mask, case.name, values["sparse"]))

    controls = {}
    for control in ("selector", "mask"):
        count, differing = 0, []
        for key, treatment in matched_controls.items():
            if key[0] != control or len({variant for variant, _, _ in treatment}) < 2:
                continue
            count += 1
            if any(values != treatment[0][2] for _, _, values in treatment[1:]):
                differing.append([case_id for _, case_id, _ in treatment])
        controls[control] = {"matched_groups": count, "differing_groups": differing}
    return {
        "mode": mode, "cases": len(cases), "exact_controls": exact_controls,
        "cancellation_cases": len(cases) - exact_controls,
        "sparse_matches": {method: all_counts[method] for method in COMPARATORS},
        "reference_disagreement_cases": len(sparse_informative_cases),
        "matches_on_reference_disagreement": {method: informative_counts[method] for method in COMPARATORS},
        "matched_sparse_controls": controls, "dense_model_failures": dense_model_failures,
        "nonuniform_cancellation_tiles": nonuniform, "informative_cases": sparse_informative_cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    report = json.loads(args.input.read_text(encoding="utf-8"))
    print(json.dumps(summarize(report), indent=2))


if __name__ == "__main__":
    main()
