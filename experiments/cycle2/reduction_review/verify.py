"""CPU-only independent D2 arithmetic and provenance verification."""

import argparse
from fractions import Fraction
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from runpy import run_path
from struct import pack, unpack


ROOT = Path(__file__).resolve().parents[3]
ENTRYPOINT = ROOT / "experiments/cycle2/reduction_semantics/run.py"
SIGN = 0x80000000
MIN_NORMAL = 0x00800000
MAX_FINITE = 0x7F7FFFFF
FLAGS = ("source_daz", "destination_daz", "result_ftz")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def fraction(word):
    require(type(word) is int and 0 <= word <= 0xFFFFFFFF
            and (word & (SIGN - 1)) <= MAX_FINITE, f"expected finite FP32 word: {word!r}")
    return Fraction(unpack("<f", pack("<I", word))[0])


def signed_flush(word):
    return word & SIGN if (word & (SIGN - 1)) < MIN_NORMAL else word


def nearest_finite(value):
    sign = SIGN if value < 0 else 0
    magnitude = abs(value)
    require(magnitude <= fraction(MAX_FINITE), "exact result outside supported finite test range")
    lower, upper = 0, MAX_FINITE
    while lower < upper:
        midpoint = (lower + upper + 1) // 2
        if fraction(midpoint) <= magnitude:
            lower = midpoint
        else:
            upper = midpoint - 1
    if lower < MAX_FINITE:
        below = magnitude - fraction(lower)
        above = fraction(lower + 1) - magnitude
        if above < below or (above == below and lower & 1):
            lower += 1
    return sign | lower


def evaluate(src, dst, mask):
    src = signed_flush(src) if mask[0] else src
    dst = signed_flush(dst) if mask[1] else dst
    total = fraction(src) + fraction(dst)
    result = SIGN if not total and src == dst == SIGN else nearest_finite(total)
    return signed_flush(result) if mask[2] else result


def expectations(cases):
    models = {}
    for mask in product((False, True), repeat=3):
        name = "+".join(name for name, flag in zip(FLAGS, mask, strict=True) if flag) or "gradual"
        models[name] = [evaluate(src, dst, mask) for _, src, dst in cases]
    return models


def verify_guard(raw, guard, reset):
    require(guard["mode"] == "supervised-gpu" and guard["outcome"] == "completed"
            and guard["exit_code"] == 0 and guard["active_after_stop"] == 0,
            "workload was not completed and cleaned up")
    image = guard["entrypoint_identity"]
    require(image["entrypoint"] == ENTRYPOINT.relative_to(ROOT).as_posix()
            and image["sha256"] == digest(ENTRYPOINT), "guard entry point differs from source")
    require(guard["reset_monitor"] == "d3d11" and guard["reset_monitor_identity"] == reset
            and reset["status"] == "ready" and reset["vendor_id"] == 0x10DE, "invalid observer evidence")
    device = raw["device"]
    require(device["device"] == reset["dxgi_name"]
            and device["compute_capability"] == [12, 0]
            and device["adapter_luid_bytes"] == reset["dxgi_luid_bytes"] == reset["cuda_luid_bytes"],
            "workload, observer and expected GPU differ")
    end = guard["hardware_end_offset_s"]
    start = guard["hardware_start_offset_s"]
    require(0 <= start <= guard["process_create_start_offset_s"] <= guard["process_resume_offset_s"]
            <= guard["root_exit_observed_offset_s"] <= guard["job_exit_observed_offset_s"] <= end
            and end - start <= guard["wall_time_limit_s"] <= 30, "invalid bounded workload interval")
    samples = guard["samples"]
    require(len(samples) >= 4, "too few guard samples")
    require(all(s["ac"] and s["gpu_c"] < guard["gpu_limit_c"] <= 80
                and s["gpu_operating_margin_c"] > 0 and not s["sw_thermal"] and not s["hw_thermal"]
                and not s["display_instability"] and not s["driver_event"]
                and s["recovery_action"] == "None" for s in samples), "adverse guard telemetry")
    require(len({(s["sw_thermal_us"], s["hw_thermal_us"]) for s in samples}) == 1,
            "thermal counter changed")
    parts = lambda bdf: tuple(int(part, 16) for part in bdf.replace(".", ":").split(":"))
    require(all(parts(s["pci_bus_id"]) == parts(reset["pci_bus_id"]) for s in samples),
            "observer and telemetry PCI devices differ")
    require(raw["device_allocation_bytes"] <= guard["allocation_declared_mib"] * 2**20,
            "allocation above declaration")
    return {
        "started_utc": guard["started_utc"], "hardware_wall_s": round(end - start, 6),
        "gpu_c_range": [min(s["gpu_c"] for s in samples), max(s["gpu_c"] for s in samples)],
    }


def verify_numeric(raw):
    require(raw["passed"] is True, "raw workload reports failure")
    # Reuse the generator only to identify fixtures and match rendered-PTX hashes.
    generator = run_path(str(ENTRYPOINT), run_name="_d2_review_source")
    mode = raw["mode"]
    cases = [(r["id"], r["source_word"], r["destination_word"]) for r in raw["cases"]]
    require(tuple(cases) == generator["CASES"][mode], "unexpected case definitions or order")
    expected = expectations(cases)
    require(raw["model_words"] == expected, "reported predictions disagree with independent oracle")
    versions = {"smoke": ("8.7",), "pilot": ("8.7", "9.3", "9.4"), "confirm": ("9.4", "9.3", "8.7")}
    plan = [(version, "main") for version in versions[mode]]
    if mode != "smoke":
        require(len({tuple(words) for words in expected.values()}) == 8, "ambiguous test vectors")
        plan.append(("9.4", "controls"))
    results = {}
    for (version, role), module in zip(plan, raw["modules"], strict=True):
        source, methods = generator["module_text"](version, 4 * len(cases), role == "controls")
        require((module["ptx_version"], module["role"]) == (version, role)
                and sha256(source.encode("ascii")).hexdigest() == module["ptx_sha256"],
                "rendered PTX or module order differs from exact record")
        for method, record in zip(methods, module["methods"], strict=True):
            output = record["result_words"]
            require(method == record["method"] and len(output) == len(cases), "method record mismatch")
            for word in output:
                fraction(word)
            models = [key for key, words in expected.items() if output == words]
            require(models == record["matching_models"], "reported model classification differs")
            for i, observed in enumerate(output):
                alternatives = {words[i] for words in expected.values()}
                require(len(alternatives) > 1 or observed in alternatives, "invariant fixture failed")
            results[f"{role}:{version}:{method}"] = {
                "matching_models": models, "words_hex": [f"{word:08x}" for word in output],
            }
    return results


def audit(path):
    guard_path = path.with_name(f"watchdog-{path.name}")
    reset_path = path.with_name(f"reset-monitor-{path.name}")
    raw, guard, reset = (json.loads(p.read_bytes()) for p in (path, guard_path, reset_path))
    safety = verify_guard(raw, guard, reset)
    return {
        "file": path.name,
        "sha256": {p.name: digest(p) for p in (path, guard_path, reset_path)},
        "guard": safety,
        "fixture_names": [case["id"] for case in raw["cases"]],
        "results": verify_numeric(raw),
    }


def self_test():
    fixtures = (
        (0x00000001, 0x00800000, 0x00800001, 0x00800000),
        (0x00800000, 0x00000001, 0x00800001, 0x00800000),
        (0x00800001, 0x80800000, 0x00000001, 0x00000000),
        (0x80800001, 0x00800000, 0x80000001, 0x80000000),
        (0x007FFFFF, 0x00000001, 0x00800000, 0x00000000),
        (0x33800000, 0x3F800000, 0x3F800000, 0x3F800000),
        (0x33800000, 0x3F800001, 0x3F800002, 0x3F800002),
        (SIGN, SIGN, SIGN, SIGN),
    )
    for src, dst, gradual, flushed in fixtures:
        require(evaluate(src, dst, (False,) * 3) == gradual, "gradual oracle smoke failed")
        require(evaluate(src, dst, (True,) * 3) == flushed, "FTZ oracle smoke failed")
    print("Independent exact-word CPU oracle checks passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="*")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    if args.paths:
        records = [audit(path) for path in args.paths]
        require(len({r["guard"]["started_utc"] for r in records}) == len(records),
                "multiple artifact pairs share a watchdog start stamp")
        print(json.dumps(records, indent=2))
    if not args.paths and not args.self_test:
        parser.error("supply raw workload files or --self-test")


if __name__ == "__main__":
    main()
