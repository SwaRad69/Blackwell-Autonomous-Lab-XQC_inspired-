"""Verify guarded PDL data and apply the frozen paired confirmation rule."""

import argparse
from collections import defaultdict
from hashlib import sha256
from itertools import combinations
import json
from math import gcd
from pathlib import Path
from statistics import median
import sys

PDL = Path(__file__).resolve().parent / "pdl"
sys.path.insert(0, str(PDL))
from analyze import summary as audit_trials

PRIMARY = ("launch_order", False)
BASELINES = {"explicit": ("programmatic", True), "implicit": ("programmatic", False)}
FROZEN_SEEDS = (362601, 362602, 362603, 362604)
MARGIN_TICKS = 64


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def guard_evidence(path, payload):
    guard_path = path.with_name("watchdog-" + path.name)
    reset_path = path.with_name("reset-monitor-" + path.name)
    guard, reset = read(guard_path), read(reset_path)
    actual_entrypoint = guard["entrypoint_identity"]
    expected_script = "confirm.py" if "holdout" in path.stem else "run.py"
    if (actual_entrypoint["entrypoint"] != f"experiments/cycle2/pdl/{expected_script}"
            or actual_entrypoint["sha256"] != digest(PDL / expected_script)):
        raise ValueError(f"{path.name}: runner hash")
    if (guard["outcome"] != "completed" or guard["exit_code"] != 0
            or guard["active_after_stop"] != 0 or not 0 < guard["elapsed_s"] <= guard["wall_time_limit_s"] <= 30):
        raise ValueError(f"{path.name}: invalid guard completion")
    if (guard["reset_monitor_identity"] != reset or reset["status"] != "ready"
            or reset["cuda_luid_bytes"] != reset["dxgi_luid_bytes"]
            or reset["cuda_luid_bytes"] != payload["device"]["adapter_luid_bytes"]):
        raise ValueError(f"{path.name}: adapter provenance")
    samples = guard["samples"]
    if (not samples or any(not s["ac"] or s["gpu_c"] >= guard["gpu_limit_c"]
                           or s["sw_thermal"] or s["hw_thermal"] or s["recovery_action"] != "None"
                           for s in samples)):
        raise ValueError(f"{path.name}: invalid telemetry")
    return {"started_utc": guard["started_utc"], "elapsed_s": guard["elapsed_s"],
            "temperature_range_c": [min(s["gpu_c"] for s in samples), max(s["gpu_c"] for s in samples)],
            "digests": {f.name: digest(f) for f in (path, guard_path, reset_path)}}


def consumer_start_offset(trial):
    return min(r[0] for r in trial["consumer_rows"]) - min(r[0] for r in trial["producer_rows"])


def compare(pairs, base):
    comparison = []
    for pair in pairs:
        baseline, primary = pair[base], pair[PRIMARY]
        span = baseline["device_span_ticks"]
        delta = span - primary["device_span_ticks"]
        comparison.append({
            "ticks_saved": delta, "percent_saved": 100 * delta / span,
            "earliest_consumer_start_advance_ticks": consumer_start_offset(baseline)
            - consumer_start_offset(primary),
            "host_time_saved_ns": baseline["host_span_ns"] - primary["host_span_ns"],
        })
    return {"rounds": comparison, "medians": {field: median(x[field] for x in comparison)
                                             for field in comparison[0]}}


def summarize_run(path):
    payload = read(path)
    audit_trials(payload)
    guard = guard_evidence(path, payload)
    groups = defaultdict(dict)
    quantum = 0
    origin = payload["trials"][0]["producer_rows"][0][0]
    for row in payload["trials"]:
        for record in row["producer_rows"] + row["consumer_rows"]:
            for stamp in record[:4]:
                quantum = gcd(quantum, stamp - origin)
        if row["round"] >= 0:
            groups[row["shape"], row["round"]][row["port"], row["trigger"]] = row
    shapes = {}
    for shape in payload["shapes"]:
        pairs = [g for (name, _), g in sorted(groups.items()) if name == shape["name"]]
        shapes[shape["name"]] = {
            "shape": shape, "rounds": len(pairs),
            "minimum_primary_overlap_ticks": min(g[PRIMARY]["observed_overlap_ticks"] for g in pairs),
            "maximum_serial_overlap_ticks": max(g["complete", False]["observed_overlap_ticks"] for g in pairs),
            "full_edge_trigger_minus_plain_producer_span_median_ticks": median(
                g["complete", True]["producer_span_ticks"] - g["complete", False]["producer_span_ticks"]
                for g in pairs),
            **{label: compare(pairs, base) for label, base in BASELINES.items()},
        }
    return {"run": path.name, "seed": payload["seed"], "marker_lattice_ticks": quantum,
            "producer_blocks_per_sm": payload["producer_max_blocks_per_sm"],
            "shapes": shapes, "guard": guard}


def qualifies(repeats):
    if tuple(r["seed"] for r in repeats) != FROZEN_SEEDS:
        raise ValueError("Replication seeds differ from the freeze")
    for r in repeats:
        short = r["shapes"]["two-wave-short"]
        spare = r["shapes"]["spare-long"]
        if not (short["rounds"] == 6 and short["minimum_primary_overlap_ticks"] > MARGIN_TICKS
                and spare["minimum_primary_overlap_ticks"] > MARGIN_TICKS
                and short["maximum_serial_overlap_ticks"] <= 0
                and all(short[name]["medians"]["percent_saved"] > 5
                        and short[name]["medians"]["ticks_saved"] > MARGIN_TICKS for name in BASELINES)):
            return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw_directory", type=Path)
    raw = parser.parse_args().raw_directory
    runs = [summarize_run(p) for p in sorted(raw.glob("pdl-*.json"))]
    for one, two in combinations(runs, 2):
        if one["guard"]["started_utc"] == two["guard"]["started_utc"]:
            raise ValueError("Duplicate watchdog start timestamp")
    repeats = [r for r in runs if r["run"].startswith("pdl-repeat-")]
    print(json.dumps({"passes_frozen_short_shape_rule": qualifies(repeats), "runs": runs},
                     indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
