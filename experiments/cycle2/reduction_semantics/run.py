"""Exact-word probe for the PTX 9.4 FP32 bulk reduction transition."""

import argparse
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cuda_driver import Cuda, create_artifact, device_ptr


SIGN = 0x80000000
FRACTION = 0x007FFFFF
MIN_NORMAL = 0x00800000
ONE = 0x3F800000
QUARTER_ULP_X3 = 0x33C00000
CANARY = bytes.fromhex("1fd18b646cba71923fe51a495faf07b8")
VERSIONS = ("8.7", "9.3", "9.4")
MODEL_BITS = ("source_daz", "destination_daz", "result_ftz")

# The first word is the shared-memory source, the second is initial global dst.
CASES = {
    "smoke": (
        ("integer", ONE, 0x40000000),
        ("negative_integer", 0xC0800000, ONE),
        ("ordinary_cancel", ONE, ONE | SIGN),
        ("normal_fraction", 0x3E800000, 0x3F000000),
    ),
    "pilot": (
        ("source_min_subnormal", 1, MIN_NORMAL),
        ("destination_min_subnormal", MIN_NORMAL, 1),
        ("positive_subnormal_result", MIN_NORMAL + 1, MIN_NORMAL | SIGN),
        ("negative_subnormal_result", (MIN_NORMAL + 1) | SIGN, MIN_NORMAL),
        ("source_negative_subnormal", SIGN | 1, MIN_NORMAL + 1),
        ("destination_negative_subnormal", MIN_NORMAL + 1, SIGN | 1),
        ("two_subnormals_to_normal", FRACTION, 1),
        ("two_small_subnormals", 1, 1),
        ("two_negative_subnormals", SIGN | 1, SIGN | 1),
        ("negative_zeroes", SIGN, SIGN),
        ("mixed_zeroes", SIGN, 0),
        ("signed_cancel", ONE, ONE | SIGN),
        ("round_up", QUARTER_ULP_X3, ONE),
        ("round_tie_even", 0x33800000, ONE),
        ("round_tie_odd", 0x33800000, ONE + 1),
        ("ordinary_add", ONE, 0x40000000),
    ),
    "confirm": (
        ("source_larger_subnormal", 0x0043210B, 0x00980005),
        ("destination_larger_subnormal", 0x00980005, 0x0043210B),
        ("near_normal_negative_source", 0x807FFFFD, 0x00980005),
        ("near_normal_negative_destination", 0x00980005, 0x807FFFFD),
        ("two_subnormals_to_negative_normal", 0x807FFFF0, 0x80000010),
        ("subnormal_input_cancellation", 0x803FFFF1, 0x00400001),
        ("normal_inputs_small_positive_output", 0x00801832, 0x80801001),
        ("normal_inputs_small_negative_output", 0x00801001, 0x80801832),
        ("largest_below_next_exponent", 0x007FFFFF, 0x00800000),
        ("normal_inputs_largest_subnormal", 0x00FFFFFF, 0x80800000),
        ("negative_subnormal_plus_negative_zero", 0x80000027, SIGN),
        ("negative_zero_plus_negative_subnormal", SIGN, 0x80000027),
        ("negative_round_away", QUARTER_ULP_X3 | SIGN, ONE | SIGN),
        ("large_normal_tie", 0x3F800000, 0x4B800000),
        ("positive_minus_negative_ordinary", 0x40800000, 0xBF000000),
        ("zero_identity_normal", 0, 0xBFBFFFFF),
    ),
}


def clamp_subnormal(word):
    return word & SIGN if 0 < (word & ~SIGN) < MIN_NORMAL else word


def coefficient(word):
    """Express a finite binary32 value as an integer multiple of 2**-149."""
    exponent = (word >> 23) & 0xFF
    fraction = word & FRACTION
    if exponent == 0xFF:
        raise ValueError("The oracle requires finite operands")
    magnitude = ((MIN_NORMAL | fraction) << (exponent - 1)) if exponent else fraction
    return -magnitude if word & SIGN else magnitude


def encode_rne(exact, negative_zero=False):
    if exact == 0:
        return SIGN if negative_zero else 0
    sign = SIGN if exact < 0 else 0
    magnitude = abs(exact)
    if magnitude < MIN_NORMAL:
        return sign | magnitude
    shift = max(0, magnitude.bit_length() - 24)
    unit = 1 << shift
    significand, remainder = divmod(magnitude, unit)
    if 2 * remainder > unit or (2 * remainder == unit and significand & 1):
        significand += 1
    if significand == (1 << 24):
        significand >>= 1
        shift += 1
    if shift >= 254:
        raise ValueError("Corpus unexpectedly overflows binary32")
    return sign | ((shift + 1) << 23) | (significand & FRACTION)


def prediction(source, dst, flags):
    source_daz, destination_daz, result_ftz = flags
    source = clamp_subnormal(source) if source_daz else source
    dst = clamp_subnormal(dst) if destination_daz else dst
    result = encode_rne(coefficient(source) + coefficient(dst), source == dst == SIGN)
    return clamp_subnormal(result) if result_ftz else result


def model_name(flags):
    return "+".join(name for name, flag in zip(MODEL_BITS, flags, strict=True) if flag) or "gradual"


def models(rows):
    return {
        model_name(flags): [prediction(source, dst, flags) for _, source, dst in rows]
        for flags in product((False, True), repeat=3)
    }


def entry(name, body, shared_bytes=0):
    scratch = f"    .shared .align 16 .b8 payload[{shared_bytes}];\n" if shared_bytes else ""
    return f"""
.visible .entry {name}(.param .u64 src, .param .u64 dst)
{{
{scratch}    .reg .u64 %src, %dst;
    .reg .u32 %smem, %bits;
    .reg .f32 %x, %y, %answer;
    ld.param.u64 %src, [src];
    ld.param.u64 %dst, [dst];
{chr(10).join(body)}
    ret;
}}
"""


def bulk_body(byte_count, qualifier):
    body = ["    mov.u32 %smem, payload;"]
    for offset in range(0, byte_count, 4):
        body += [
            f"    ld.global.b32 %bits, [%src+{offset}];",
            f"    st.shared.b32 [%smem+{offset}], %bits;",
        ]
    body += [
        "    fence.proxy.async.shared::cta;",
        "    cp.reduce.async.bulk.global.shared::cta.bulk_group"
        f".add{qualifier}.f32 [%dst], [%smem], {byte_count};",
        "    cp.async.bulk.commit_group;",
        "    cp.async.bulk.wait_group 0;",
    ]
    return body


def scalar_body(byte_count, operation):
    body = []
    for offset in range(0, byte_count, 4):
        body.append(f"    ld.global.f32 %x, [%src+{offset}];")
        if operation.startswith("red."):
            body.append(f"    {operation} [%dst+{offset}], %x;")
        else:
            body += [
                f"    ld.global.f32 %y, [%dst+{offset}];",
                f"    {operation} %answer, %x, %y;",
                f"    st.global.f32 [%dst+{offset}], %answer;",
            ]
    return body


def module_text(version, byte_count, extended):
    module = f".version {version}\n.target sm_120\n.address_size 64\n"
    module += entry("bulk_default", bulk_body(byte_count, ""), shared_bytes=byte_count)
    names = ["bulk_default"]
    if extended:
        for name, variant in (
            ("alu_gradual", "add.rn.f32"),
            ("alu_ftz", "add.rn.ftz.f32"),
            ("red_default", "red.global.add.f32"),
            ("red_noftz", "red.global.add.noftz.f32"),
        ):
            module += entry(name, scalar_body(byte_count, variant))
            names.append(name)
        module += entry("bulk_noftz", bulk_body(byte_count, ".noftz"), shared_bytes=byte_count)
        names.append("bulk_noftz")
    return module, names


def words(payload):
    return list(struct.unpack("<" + "I" * (len(payload) // 4), payload))


def packed(values):
    return struct.pack("<" + "I" * len(values), *values)


def validate(method, actual, expected, rows):
    gradual = expected["gradual"]
    flushed = expected["source_daz+destination_daz+result_ftz"]
    stable = [i for i in range(len(rows)) if len({values[i] for values in expected.values()}) == 1]
    if any(actual[i] != gradual[i] for i in stable):
        raise ValueError(f"{method} disagrees with an invariant reference case")
    if method == "alu_gradual" and actual != gradual:
        raise ValueError("Gradual-underflow ALU control differs from exact oracle")
    if method == "alu_ftz" and actual != flushed:
        raise ValueError("FTZ ALU control differs from exact oracle")


def self_test():
    all_flags = (True, True, True)
    assert prediction(1, MIN_NORMAL, (False, False, False)) == MIN_NORMAL + 1
    assert prediction(1, MIN_NORMAL, all_flags) == MIN_NORMAL
    assert prediction(MIN_NORMAL + 1, MIN_NORMAL | SIGN, (False, False, False)) == 1
    assert prediction((MIN_NORMAL + 1) | SIGN, MIN_NORMAL, all_flags) == SIGN
    assert prediction(QUARTER_ULP_X3, ONE, (False, False, False)) == ONE + 1
    assert prediction(0x33800000, ONE, (False, False, False)) == ONE
    assert prediction(0x33800000, ONE + 1, (False, False, False)) == ONE + 2
    for mode, rows in CASES.items():
        expected = models(rows)
        assert words(packed([s for _, s, _ in rows])) == [s for _, s, _ in rows]
        assert len(rows) in (4, 16)
        if mode != "smoke":
            assert len({tuple(values) for values in expected.values()}) == 8
        for method, pattern in (("alu_gradual", "gradual"),
                                ("alu_ftz", "source_daz+destination_daz+result_ftz")):
            validate(method, expected[pattern], expected, rows)
    assert set(CASES["pilot"]).isdisjoint(CASES["confirm"])
    legacy, _ = module_text("8.7", 64, False)
    transitional, _ = module_text("9.3", 64, False)
    latest, methods = module_text("9.4", 64, True)
    default, _ = module_text("9.4", 64, False)
    assert legacy.splitlines()[1:] == transitional.splitlines()[1:] == default.splitlines()[1:]
    assert latest.startswith(default)
    assert "bulk_group.add.noftz.f32" in latest and len(methods) == 6
    assert legacy.count("\n.visible .entry ") == 1
    assert latest.count("\n.visible .entry ") == 6
    print("Exact-word oracle, cohort, eight model signatures and PTX construction passed.")


def run(mode, output_path):
    root = Path(__file__).resolve().parents[3]
    raw = (root / "results" / "raw" / "cycle2").resolve()
    if not raw.is_relative_to(root) or not output_path.resolve().is_relative_to(raw):
        raise ValueError("Output must be under results/raw/cycle2")
    rows = CASES[mode]
    expected = models(rows)
    source = packed([s for _, s, _ in rows])
    initial = packed([d for _, _, d in rows])
    versions = VERSIONS[:1] if mode == "smoke" else VERSIONS
    if mode == "confirm":
        versions = tuple(reversed(versions))
    module_plan = [(version, "main") for version in versions]
    if mode != "smoke":
        module_plan.append(("9.4", "controls"))
    result = {
        "mode": mode,
        "cases": [{"id": name, "source_word": s, "destination_word": d} for name, s, d in rows],
        "device_allocation_bytes": 2 * (len(source) + 2 * len(CANARY)),
        "model_words": expected,
        "modules": [],
    }
    with create_artifact(output_path) as output:
        try:
            with Cuda() as driver:
                result["device"] = driver.info
                src = driver.allocate(len(source) + 2 * len(CANARY))
                dst = driver.allocate(len(initial) + 2 * len(CANARY))
                source_image = CANARY + source + CANARY
                driver.write(src, source_image)
                for version, role in module_plan:
                    ptx, methods = module_text(version, len(source), role == "controls")
                    module_record = {
                        "ptx_version": version,
                        "role": role,
                        "ptx_sha256": sha256(ptx.encode("ascii")).hexdigest(),
                        "methods": [],
                    }
                    result["modules"].append(module_record)
                    module = driver.load(ptx)
                    for method in methods:
                        driver.write(dst, CANARY + initial + CANARY)
                        fn = driver.function(module, method)
                        driver.launch(fn, 1, 1,
                                      (device_ptr(src + len(CANARY)), device_ptr(dst + len(CANARY))))
                        driver.synchronize()
                        out = driver.read(dst, len(initial) + 2 * len(CANARY))
                        if (out[:len(CANARY)] != CANARY or out[-len(CANARY):] != CANARY
                                or driver.read(src, len(source_image)) != source_image):
                            raise ValueError("Transfer guard words or source changed")
                        actual = words(out[len(CANARY):-len(CANARY)])
                        module_record["methods"].append({
                            "method": method,
                            "result_words": actual,
                            "matching_models": [name for name, pattern in expected.items()
                                                if actual == pattern],
                        })
                        validate(method, actual, expected, rows)
            result["passed"] = True
        except BaseException as error:
            result.update(passed=False, error=str(error))
            raise
        finally:
            json.dump(result, output, indent=2)
            output.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=CASES, default="pilot")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    elif args.output is None:
        parser.error("--output is required for a guarded run")
    else:
        run(args.mode, args.output)


if __name__ == "__main__":
    main()
