"""Audit guarded M1 records and compute paired cache-retention contrasts."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import median


CONTROL_LABELS = ("warm_reference", "pressured_first", "normal_no_replay", "last_no_replay")
REPLAY_HINTS = ("default", "normal", "unchanged")
REPLAY_PATHS = ("ldg", "async")


def condition(row):
    return tuple(row[key] for key in ("label", "warm_hint", "replay_path",
                                       "replay_hint", "pressure_bytes"))


def distribution(values):
    return {"n": len(values), "min": min(values), "median": median(values), "max": max(values)}


def check_guard(guard, reset, manifest):
    if guard["outcome"] != "completed" or guard["exit_code"] != 0 or guard["active_after_stop"] != 0:
        raise ValueError("watchdog did not report a clean and contained completion")
    if guard["reset_monitor"] != "d3d11" or guard["reset_monitor_identity"] != reset:
        raise ValueError("reset observer does not match the watcher record")
    luid = manifest["device"]["adapter_luid_bytes"]
    if reset["status"] != "ready" or reset["cuda_luid_bytes"] != luid or reset["dxgi_luid_bytes"] != luid:
        raise ValueError("experiment and reset observer device identities differ")
    samples = guard["samples"]
    stamps = [sample["source_time"] for sample in samples]
    if len(samples) < 4 or stamps != sorted(set(stamps)):
        raise ValueError("watchdog telemetry is incomplete or out of order")
    if any(not sample["ac"] or sample["gpu_c"] >= guard["gpu_limit_c"]
           or sample["gpu_operating_margin_c"] <= 0 or sample["sw_thermal"] or sample["hw_thermal"]
           or sample["recovery_action"] != "None" or sample["driver_event"] or sample["display_instability"]
           for sample in samples):
        raise ValueError("watchdog telemetry contains a fault")
    if len({(sample["sw_thermal_us"], sample["hw_thermal_us"]) for sample in samples}) != 1:
        raise ValueError("thermal counter changed")
    if max(sample["gpu_c"] for sample in samples[:3]) > 60 or guard["gpu_limit_c"] > 80:
        raise ValueError("watchdog temperature policy not met")
    bounded_s = guard["hardware_end_offset_s"] - guard["hardware_start_offset_s"]
    if not 0 <= bounded_s <= guard["wall_time_limit_s"] <= 30:
        raise ValueError("hardware interval exceeds the watchdog limit")
    if manifest["allocated_bytes"] > guard["allocation_declared_mib"] * 1024**2:
        raise ValueError("explicit buffers exceeded the declared allocation")
    return {
        "started_utc": guard["started_utc"],
        "hardware_window_s": round(bounded_s, 6),
        "temperature_c": [min(s["gpu_c"] for s in samples), max(s["gpu_c"] for s in samples)],
        "samples": len(samples),
    }


def block_estimates(rows, measurement):
    def per_load(row):
        return row[measurement] / row["steps"]

    controls = {row["label"]: per_load(row) for row in rows if row["label"] in CONTROL_LABELS}
    span = controls["pressured_first"] - controls["warm_reference"]
    baseline_effect = controls["normal_no_replay"] - controls["last_no_replay"]
    effects = {"controls": controls, "warm_cold_span": span, "initial_priority_effect": baseline_effect}
    replay = {(row["replay_path"], row["replay_hint"], row["warm_hint"]): per_load(row)
              for row in rows if row["label"] == "replay"}
    if replay:
        effects["replay"] = {}
        for hint in REPLAY_HINTS:
            by_path = {
                path: {
                    "normal": replay[path, hint, "normal"], "last": replay[path, hint, "last"],
                    "priority_effect": replay[path, hint, "normal"] - replay[path, hint, "last"],
                } for path in REPLAY_PATHS
            }
            effects["replay"][hint] = {
                "paths": by_path,
                "async_minus_ldg_priority_effect": (
                    by_path["async"]["priority_effect"] - by_path["ldg"]["priority_effect"]),
                "async_minus_ldg_normal": by_path["async"]["normal"] - by_path["ldg"]["normal"],
                "async_minus_ldg_last": by_path["async"]["last"] - by_path["ldg"]["last"],
            }
    return effects


def audit_run(path):
    guard_path = path.with_name(f"watchdog-{path.stem}.json")
    reset_path = path.with_name(f"reset-monitor-{path.stem}.json")
    payload = path.read_bytes()
    records = [json.loads(line) for line in payload.splitlines()]
    if not records or records[0]["type"] != "manifest":
        raise ValueError("missing manifest")
    manifest = records[0]
    if any(row["type"] not in ("trial_started", "trial") for row in records[1:]):
        raise ValueError("unexpected record or explicit experiment error")
    guard = json.loads(guard_path.read_text(encoding="utf-8"))
    reset = json.loads(reset_path.read_text(encoding="utf-8"))
    supervision = check_guard(guard, reset, manifest)

    plan = manifest["plan"]
    expected = Counter(condition(row) for row in plan["trials"])
    args = manifest["args"]
    trial_keys = [(row["block"], row["order"]) for row in records[1:]]
    expected_keys = [(block, order) for block in range(args["blocks"])
                     for order in range(len(plan["trials"])) for _ in range(2)]
    if trial_keys != expected_keys:
        raise ValueError("incomplete records or unexpected trial ordering")

    by_block = [[] for _ in range(args["blocks"])]
    for start, trial in zip(records[1::2], records[2::2], strict=True):
        if start["type"] != "trial_started" or trial["type"] != "trial" or condition(start) != condition(trial):
            raise ValueError("start/end trial conditions disagree")
        if (trial["correct"] is not True or trial["observed_checks"] != trial["expected_checks"]
                or trial["observed_index"] != trial["expected_index"]
                or trial["cycles"] <= 0 or trial["timer_ticks"] <= 0
                or trial["steps"] != plan["probe_steps"] or trial["steps"] <= 0):
            raise ValueError("trial failed correctness or timer checks")
        by_block[trial["block"]].append(trial)
    if any(Counter(condition(row) for row in block) != expected for block in by_block):
        raise ValueError("complete block does not match the planned conditions")

    trials = [row for block in by_block for row in block]
    result = {
        "run": path.name, "profile": args["profile"], "seed": args["seed"],
        "hot_bytes": plan["hot_bytes"], "hot_offset": plan["hot_offset"],
        "pressure_quarters": args["pressure_quarters"], "l2_bytes": manifest["l2_bytes"],
        "ptx_sha256": manifest["ptx_sha256"], "allocated_bytes": manifest["allocated_bytes"],
        "files_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in (path, guard_path, reset_path)},
        "supervision": supervision, "trials": len(trials),
        "smids": dict(sorted(Counter(row["smid"] for row in trials).items())),
        "clock64_cycles_per_globaltimer_tick": distribution(
            [row["cycles"] / row["timer_ticks"] for row in trials]),
        "trial_host_wall_seconds": distribution([row["host_wall_seconds"] for row in trials]),
    }
    if args["profile"] != "smoke":
        result["block_estimates"] = estimates = {
            key: [block_estimates(block, measurement) for block in by_block] for key, measurement in (
                ("clock64_cycles_per_load", "cycles"), ("globaltimer_ticks_per_load", "timer_ticks"))
        }
        contrasts = ("warm_cold_span", "initial_priority_effect")
        result["within_process"] = {
            unit: {key: distribution([block[key] for block in blocks]) for key in contrasts}
            for unit, blocks in estimates.items()
        }
        if args["profile"] == "replay":
            for unit, blocks in estimates.items():
                result["within_process"][unit]["interactions"] = {
                    hint: distribution([block["replay"][hint]["async_minus_ldg_priority_effect"]
                                        for block in blocks])
                    for hint in REPLAY_HINTS
                }
    return result


def across_processes(runs):
    grouped = {}
    for run in runs:
        if run["profile"] == "replay":
            key = (run["ptx_sha256"], run["hot_bytes"], run["pressure_quarters"])
            grouped.setdefault(key, []).append(run)
    summaries = []
    for key, group in grouped.items():
        estimates = [
            {"run": run["run"], "seed": run["seed"], "hot_offset": run["hot_offset"],
             **{hint: run["within_process"]["clock64_cycles_per_load"]["interactions"][hint]["median"]
                for hint in REPLAY_HINTS}}
            for run in group
        ]
        summaries.append({
            "ptx_sha256": key[0], "hot_bytes": key[1], "pressure_quarters": key[2],
            "process_medians_cycles_per_load": estimates,
            "across_processes": {hint: distribution([run[hint] for run in estimates])
                                 for hint in REPLAY_HINTS},
        })
    return summaries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        if len({path.resolve() for path in args.files}) != len(args.files):
            raise ValueError("duplicate raw path")
        runs = [audit_run(path) for path in sorted(args.files)]
        if len({run["supervision"]["started_utc"] for run in runs}) != len(runs):
            raise ValueError("duplicate watcher start times")
        result = {"runs": runs, "grouped_replay": across_processes(runs)}
        print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"M1 analysis failed: {error}\n")


if __name__ == "__main__":
    main()
