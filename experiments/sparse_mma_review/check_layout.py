"""Decode the C1 probe fixture bytes and audit exact integer-scaled products on CPU."""

from hashlib import sha256
from itertools import combinations
from pathlib import Path
import runpy
import struct


PROBE = Path(__file__).resolve().parents[1] / "sparse_mma" / "probe.py"
ROWS, COLS, K = range(16), range(8), range(32)
LEGAL_MASKS = {0x4, 0x8, 0x9, 0xC, 0xD, 0xE}
INPUT_RECORD = struct.Struct("<31I")
OUTPUT_RECORD = struct.Struct("<24I")


def fixed(value, fraction_bits):
    numerator, denominator = float(value).as_integer_ratio()
    quotient, remainder = divmod(numerator << fraction_bits, denominator)
    if remainder:
        raise ValueError(f"{value} is outside the 2^-{fraction_bits} grid")
    return quotient


def half_units(word, upper):
    bits = (word >> (16 * upper)) & 0xFFFF
    exponent, mantissa = (bits >> 10) & 31, bits & 1023
    if exponent == 31:
        raise ValueError("nonfinite FP16 in bounded fixture")
    magnitude = ((1024 + mantissa) << (exponent - 1)) if exponent else mantissa
    return -magnitude if bits >> 15 else magnitude


def accumulator_location(row, col):
    # PTX 9.2 Figure 83.
    return 4 * (row % 8) + col // 2, 2 * (row // 8) + col % 2


def metadata(records, row, four_wide_group, selector):
    # PTX 9.2 Figure 122, decoded in matrix order rather than lane order.
    lane = 4 * (row % 8) + 2 * selector + four_wide_group // 4
    bit = 16 * (row // 8) + 4 * (four_wide_group % 4)
    nibble = (records[lane][12] >> bit) & 15
    if nibble not in LEGAL_MASKS:
        raise ValueError(f"invalid active metadata {nibble:#x} at ({row}, {four_wide_group})")
    return nibble & 3, nibble >> 2


def decode_sparse_a(records, selector):
    # PTX 9.2 Figure 120. A register holds two selected elements per group.
    a = [[0] * 32 for _ in ROWS]
    masks = []
    for row in ROWS:
        positions = []
        for block in range(8):
            lane = 4 * (row % 8) + block % 4
            register = 4 + 2 * (block // 4) + row // 8
            for rank, offset in enumerate(metadata(records, row, block, selector)):
                k = 4 * block + offset
                positions.append(k)
                a[row][k] = half_units(records[lane][register], rank)
        masks.append(positions)
    return a, masks


def decode_dense_a(records, base):
    # PTX 9.2 Figure 79.
    return [
        [
            half_units(records[4 * (row % 8) + (k % 8) // 2][base + 2 * (k // 8) + row // 8], k % 2)
            for k in range(16)
        ]
        for row in ROWS
    ]


def decode_b(records, base, k_range):
    # PTX 9.2 Figures 81 and 121 use the same layout over K=16 and K=32.
    return [
        [half_units(records[4 * col + (k % 8) // 2][base + k // 8], k % 2) for col in COLS]
        for k in k_range
    ]


def require_equal(label, left, right):
    if left != right:
        raise ValueError(f"{label} mismatch")


def exact_matrix_units(a, b, c):
    return [
        c[row][col] + sum(x * b[k][col] for k, x in enumerate(a[row]))
        for row in ROWS
        for col in COLS
    ]


def audit_case(probe, case):
    records = tuple(INPUT_RECORD.iter_unpack(probe["pack_case"](case)))
    require_equal("warp size", len(records), 32)
    a_expected = [[fixed(value, 24) for value in row] for row in case.a]
    b_expected = [[fixed(value, 24) for value in row] for row in case.b]
    c = [[fixed(value, 48) for value in row] for row in case.c]
    for row in ROWS:
        for col in COLS:
            lane, register = accumulator_location(row, col)
            value = struct.unpack("<f", struct.pack("<I", records[lane][register]))[0]
            require_equal("C fragment", fixed(value, 48), c[row][col])

    a, masks = decode_sparse_a(records, case.selector)
    b = decode_b(records, 8, K)
    require_equal("sparse A coordinates", a, a_expected)
    require_equal("sparse B coordinates", b, b_expected)
    for row in ROWS:
        expected_mask = [4 * group + offset for group, pair in enumerate(case.pairs[row])
                         for offset in pair]
        require_equal("decoded metadata", masks[row], expected_mask)

    for base, start in ((13, 0), (19, 16)):
        require_equal("dense half A coordinates", decode_dense_a(records, base),
                      [row[start:start + 16] for row in a_expected])
        require_equal("dense half B coordinates", decode_b(records, base + 4, range(16)),
                      b_expected[start:start + 16])

    exact = exact_matrix_units(a_expected, b_expected, c)
    require_equal("decoded sparse exact output", exact_matrix_units(a, b, c), exact)
    if all(row == masks[0] for row in masks):
        a_compact = decode_dense_a(records, 25)
        b_compact = decode_b(records, 29, range(16))
        require_equal("compacted dense A coordinates", a_compact,
                      [[row[k] for k in masks[0]] for row in a_expected])
        require_equal("compacted dense B coordinates", b_compact,
                      [b_expected[k] for k in masks[0]])
        require_equal("compacted dense exact output", exact_matrix_units(a_compact, b_compact, c),
                      exact)

    # Compare the probe's reported reference after deriving an independent expectation.
    primary = [fixed(struct.unpack("<f", struct.pack("<I", bits))[0], 48)
               for bits in probe["exact_output"](case)]
    require_equal("independent exact result", primary, exact)


def audit_output_mapping(probe):
    names = ("sparse", "compact", "lo", "hi", "lo_hi", "hi_lo")
    synthetic = {name: [1000 * j + i + 1 for i in range(128)] for j, name in enumerate(names)}
    records = [[None] * 24 for _ in range(32)]
    for row in ROWS:
        for col in COLS:
            lane, slot = accumulator_location(row, col)
            for variant, name in enumerate(names):
                records[lane][4 * variant + slot] = synthetic[name][8 * row + col]
    payload = b"".join(OUTPUT_RECORD.pack(*record) for record in records)
    require_equal("output unpack coordinates", probe["unpack_output"](payload), synthetic)


def audit_confirm_pairs(probe):
    # The compact A/B and C records are unchanged for an isolated mask treatment.
    # An isolated selector treatment additionally preserves all sparse A/B records.
    strata = {}
    for case in probe["cases_for"]("confirm"):
        if case.exact_control:
            continue
        records = tuple(INPUT_RECORD.iter_unpack(probe["pack_case"](case)))
        compact_key = tuple(record[:4] + record[25:] for record in records)
        sparse_key = tuple(record[4:12] for record in records)
        masks = tuple(metadata(records, 0, block, case.selector) for block in range(8))
        strata.setdefault(compact_key, set()).add((case.selector, masks, sparse_key))
    mask_pairs = selector_pairs = 0
    for variants in strata.values():
        for left, right in combinations(variants, 2):
            left_selector, left_mask, left_ab = left
            right_selector, right_mask, right_ab = right
            mask_pairs += left_selector == right_selector and left_mask != right_mask
            selector_pairs += (
                left_selector != right_selector and left_mask == right_mask and left_ab == right_ab
            )
    if not mask_pairs or not selector_pairs:
        raise ValueError("missing confirmatory mask-only or selector-only pairs")
    print(f"confirm: {mask_pairs} mask-only and {selector_pairs} selector-only pairs verified")


def main():
    source = PROBE.read_bytes()
    probe = runpy.run_path(str(PROBE))
    print(f"probe_sha256={sha256(source).hexdigest()}")
    for mode in ("smoke", "pilot", "confirm"):
        cases = probe["cases_for"](mode)
        for case in cases:
            try:
                audit_case(probe, case)
            except ValueError as exc:
                raise ValueError(f"{mode}/{case.name}: {exc}") from exc
        print(f"{mode}: {len(cases)} packed fixture(s) verified")
    audit_confirm_pairs(probe)
    audit_output_mapping(probe)
    print("Synthetic 32-lane output mapping verified for all six variants")


if __name__ == "__main__":
    main()
