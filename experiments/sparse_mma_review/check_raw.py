"""Audit C1 raw words and watchdog records without importing the probe or analysis."""

from collections import Counter, defaultdict
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import re
import struct


ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "results" / "raw"
RUNS = ("smoke-01", "pilot-01", "confirm-01", "confirm-02")
METHODS = ("sparse", "compact", "lo_hi", "hi_lo")
CASE_ID = re.compile(
    r"mask([0-3])([0-3])-small(\d+)-large(None|\d+)-p(\d+)-(pos|neg)-m(\d+)-sel([01])"
)


def read(prefix, run):
    return json.loads((RAW / f"{prefix}c1-{run}.json").read_bytes())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def matched_controls(cases):
    groups = defaultdict(list)
    differences = Counter()
    for case in cases:
        first, second, small, large, p, sign, m, selector = CASE_ID.fullmatch(case["id"]).groups()
        mask = int(first), int(second)
        small, large = int(small), int(large)
        compact_slots = tuple(2 * (k // 4) + mask.index(k % 4) for k in (small, large))
        groups[compact_slots, p, sign, m].append((mask, (small, large), int(selector), case))
    for group in groups.values():
        for left, right in combinations(group, 2):
            left_mask, left_positions, left_selector, left_case = left
            right_mask, right_positions, right_selector, right_case = right
            if left_mask != right_mask and left_selector == right_selector:
                comparison = "mask"
            elif (left_mask, left_positions) == (right_mask, right_positions) and left_selector != right_selector:
                comparison = "selector"
            else:
                continue
            differences[f"{comparison}_pairs"] += 1
            for method in METHODS:
                equal = left_case["output_f32_bits"][method] == right_case["output_f32_bits"][method]
                differences[f"{comparison}_{method}_equal"] += equal
    return dict(differences)


def tdpa25_units(terms):
    """T-FDPA alignment and FP32 output truncation in integer units of 2^-48."""
    largest_bit = max(abs(value).bit_length() for value in terms) - 1
    align_drop = max(0, largest_bit - 25)

    def truncate(value, bits):
        truncated = (abs(value) >> bits) << bits
        return -truncated if value < 0 else truncated

    summed = sum(truncate(value, align_drop) for value in terms)
    return truncate(summed, max(0, abs(summed).bit_length() - 24))


def dense_model_prediction(p, sign, m, small, large):
    unit = sign * (1 << 48)
    products = (m * sign * (1 << (48 - p)), -unit)
    first_half = [value for value, k in zip(products, (small, large)) if k < 16]
    second_half = [value for value, k in zip(products, (small, large)) if k >= 16]
    lo = tdpa25_units([unit, *first_half])
    hi = tdpa25_units([unit, *second_half])
    return {
        "compact": tdpa25_units([unit, *products]),
        "lo": lo,
        "hi": hi,
        "lo_hi": tdpa25_units([lo, *second_half]),
        "hi_lo": tdpa25_units([hi, *first_half]),
    }


def audit_words(document):
    controls = Counter()
    counts = Counter()
    by_residual = defaultdict(Counter)
    numerical = []
    for case in document["cases"]:
        outputs = case["output_f32_bits"]
        expected = case["expected_f32_bits"]
        require(len(expected) == 128, f"{case['id']} expected shape")
        require(all(len(words) == 128 for words in outputs.values()), f"{case['id']} output shape")
        require(all(0 <= value <= 0xFFFFFFFF and (value & 0x7F800000) != 0x7F800000
                    for words in outputs.values() for value in words), f"{case['id']} nonfinite word")
        require(case["finite"], f"{case['id']} finite flag")
        if case["exact_control_passed"] is not None:
            require(case["exact_control_passed"], f"{case['id']} failed exact control")
            controls["passed"] += 1
            for name in METHODS:
                if name in outputs:
                    equal = all(a == b or ((a | b) & 0x7FFFFFFF) == 0
                                for a, b in zip(outputs[name], expected, strict=True))
                    require(equal, f"{case['id']} exact {name} mismatch")
            continue

        match = CASE_ID.fullmatch(case["id"])
        require(match is not None, f"unknown cancellation case {case['id']}")
        _, _, small, large, p, sign, m, _ = match.groups()
        sign_value = -1 if sign == "neg" else 1
        target, = struct.unpack("<I", struct.pack("<f", sign_value * int(m) * 2.0 ** -int(p)))
        require(expected == [target] * 128, f"{case['id']} independent exact target")
        require(all(len(set(words)) == 1 for words in outputs.values()), f"{case['id']} mixed tile")
        numerical.append(case)
        informative = len({tuple(expected), *(tuple(outputs[name]) for name in METHODS[1:])}) > 1
        counts["informative"] += informative
        for name in METHODS:
            counts[f"{name}_vs_exact"] += outputs[name] == expected
            if name != "sparse":
                counts[f"sparse_vs_{name}"] += outputs["sparse"] == outputs[name]
                if informative:
                    counts[f"informative_sparse_vs_{name}"] += outputs["sparse"] == outputs[name]
        for name, units in dense_model_prediction(int(p), sign_value, int(m), int(small), int(large)).items():
            bits, = struct.unpack("<I", struct.pack("<f", units * 2.0 ** -48))
            counts[f"model_{name}_hits"] += outputs[name] == [bits] * 128
        residual = by_residual[f"{m}*2^-{p}"]
        residual["tiles"] += 1
        residual["exact"] += outputs["sparse"] == expected
        residual["zero"] += outputs["sparse"][0] in (0, 0x80000000)
        counts["half_orders_different"] += outputs["lo_hi"] != outputs["hi_lo"]
        counts["sparse_positive_zero"] += outputs["sparse"][0] == 0
        counts["sparse_negative_zero"] += outputs["sparse"][0] == 0x80000000
    return {
        "case_tiles": len(document["cases"]),
        "exact_controls": controls["passed"],
        "numerical_tiles": len(numerical),
        "counts": dict(counts),
        "by_residual": dict(by_residual),
        "matched": matched_controls(numerical),
    }


def audit_guard(experiment, guard, monitor):
    require(guard["outcome"] == "completed" and guard["exit_code"] == 0, "watchdog outcome")
    require(guard["active_after_stop"] == 0, "process tree not empty")
    require(guard["elapsed_s"] < guard["wall_time_limit_s"], "duration outside watchdog cap")
    require(guard["reset_monitor_identity"] == monitor and monitor["status"] == "ready", "DXGI monitor identity")
    require(monitor["vendor_id"] == 0x10DE, "expected NVIDIA adapter")
    require(experiment["device"]["device"] == monitor["dxgi_name"], "CUDA and DXGI device names")
    require(experiment["device"]["adapter_luid_bytes"] == monitor["cuda_luid_bytes"]
            == monitor["dxgi_luid_bytes"], "CUDA and DXGI LUIDs")
    require(experiment["device_allocation_bytes"] <= guard["allocation_declared_mib"] * 2**20,
            "workload allocation declaration")
    samples = guard["samples"]
    require(len(samples) > 0, "missing telemetry")
    minimum_free = min(s["free_mib"] for s in samples)
    require(experiment["device_allocation_bytes"] <= 0.7 * minimum_free * 2**20,
            "byte allocation outside live memory limit")
    require(all(s["ac"] and not (s["sw_thermal"] or s["hw_thermal"] or s["driver_event"]
                                or s["display_instability"]) and s["recovery_action"] == "None"
                and s["gpu_c"] < guard["gpu_limit_c"] for s in samples), "unsafe telemetry sample")
    require(all(int(s["pci_bus_id"].split(":")[0], 16) == int(monitor["pci_bus_id"].split(":")[0], 16)
                and s["pci_bus_id"].split(":", 1)[1] == monitor["pci_bus_id"].split(":", 1)[1]
                for s in samples), "PCI adapter mismatch")
    require(len({(s["sw_thermal_us"], s["hw_thermal_us"]) for s in samples}) == 1,
            "thermal counter changes")
    return {
        "start_utc": guard["started_utc"],
        "wall_seconds": guard["elapsed_s"],
        "process_create_offset_seconds": guard["process_create_start_offset_s"],
        "telemetry_samples": len(samples),
        "gpu_c_min_max": [min(s["gpu_c"] for s in samples), max(s["gpu_c"] for s in samples)],
        "min_free_mib": minimum_free,
        "cpu_temperature_available": any(s["cpu_c"] is not None for s in samples),
        "entrypoint_sha256": guard["entrypoint_identity"]["sha256"],
    }


def main():
    previous = None
    for name in RUNS:
        document = read("", name)
        monitor = read("reset-monitor-", name)
        guard = read("watchdog-", name)
        summary = audit_words(document)
        summary["guard"] = audit_guard(document, guard, monitor)
        if name.startswith("confirm"):
            if previous is not None:
                require(previous["cases"] == document["cases"], "confirmation records differ")
                for field in ("ptx_sha256", "packed_input_sha256", "device_allocation_bytes"):
                    require(previous[field] == document[field], f"confirmation {field} differs")
                summary["confirmed_word_for_word_repeat"] = sum(
                    len(words) for case in document["cases"] for words in case["output_f32_bits"].values()
                )
            previous = document
        summary["raw_sha256"] = sha256((RAW / f"c1-{name}.json").read_bytes()).hexdigest()
        print(name, json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
