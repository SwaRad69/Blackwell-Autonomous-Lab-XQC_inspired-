"""Recompute PDL marker and round-level contrasts from a completed pilot."""

import argparse
from collections import defaultdict
from itertools import product
import json
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import PORTS, Shape, check_records


FIELDS = ("device_span_ticks", "producer_span_ticks", "producer_start_spread_ticks",
          "observed_overlap_ticks", "observed_before_last_trigger_mark_ticks")


def summary(payload):
    if payload["status"] != "passed":
        raise ValueError("Only completed PDL runs can be analyzed")
    shapes = {shape["name"]: Shape(**shape) for shape in payload["shapes"]}
    rounds = payload["rounds"]
    groups = defaultdict(dict)
    conditions = set(product(PORTS, (False, True)))
    for trial in payload["trials"]:
        shape = shapes[trial["shape"]]
        shape.validate()
        key = (trial["port"], trial["trigger"])
        group = groups[(shape.name, trial["round"])]
        if key in group:
            raise ValueError("Duplicate graph cell in one randomized block")
        p_rows, c_rows = trial["producer_rows"], trial["consumer_rows"]
        check_records(p_rows, c_rows, shape, trial["seed"], trial["port"])
        p_first = min(row[0] for row in p_rows)
        p_end = max(row[2] for row in p_rows)
        c_first = min(row[0] for row in c_rows)
        measured = (
            max(row[3] for row in c_rows) - p_first,
            p_end - p_first,
            max(row[0] for row in p_rows) - p_first,
            p_end - c_first,
            max(row[1] for row in p_rows) - c_first,
        )
        if measured != tuple(trial[field] for field in FIELDS):
            raise ValueError("Recorded summary does not match the original CTA markers")
        group[key] = trial
    if set(groups) != set(product(shapes, range(-1, rounds))):
        raise ValueError("Unexpected or missing randomized blocks")
    if any(set(group) != conditions or len({t["seed"] for t in group.values()}) != 1
           for group in groups.values()):
        raise ValueError("Expected a complete, seed-paired graph factorial")

    results = {}
    for name in shapes:
        selected = [groups[name, index] for index in range(rounds)]
        cells = {}
        for port, trigger in sorted(conditions):
            cell_trials = [block[port, trigger] for block in selected]
            cells[f"{port}/trigger={int(trigger)}"] = {
                **{field: median(t[field] for t in cell_trials) for field in FIELDS},
                "early_marker_count": sum(t["observed_overlap_ticks"] > 0 for t in cell_trials),
            }
        contrasts = {}
        for port in PORTS:
            contrasts[f"{port}/trigger-minus-plain"] = {
                field: [block[port, True][field] - block[port, False][field] for block in selected]
                for field in FIELDS[:3]
            }
        for trigger in (False, True):
            contrasts[f"launch-order-plain-minus-programmatic/trigger={int(trigger)}"] = [
                block["launch_order", False]["device_span_ticks"]
                - block["programmatic", trigger]["device_span_ticks"] for block in selected
            ]
        results[name] = {"per_cell_medians": cells, "paired_differences": contrasts}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    args = parser.parse_args()
    payload = json.loads(args.artifact.read_bytes())
    print(json.dumps(summary(payload), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
