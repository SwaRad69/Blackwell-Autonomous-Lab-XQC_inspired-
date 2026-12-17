"""Recalculate the archived PDL and FP32 results with no CUDA imports."""

from collections import Counter
from functools import cache
import json
from itertools import product
from math import gcd
from pathlib import Path
from random import Random
from statistics import median


ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "results/raw/cycle2"
ARMS = tuple(product(("complete", "programmatic", "launch_order"), (False, True)))
SIGN = 1 << 31
MIN_NORMAL = 1 << 23
MASK = (1 << 32) - 1


def read(path):
    return json.loads(path.read_bytes())


def check(condition, context):
    if not condition:
        raise ValueError(context)


@cache
def recurrence_coefficients(steps):
    # Iterate the affine map on 0 and 1 to infer its intercept and slope.
    zero, one = 0, 1
    for _ in range(steps):
        zero = (1664525 * zero + 1013904223) & MASK
        one = (1664525 * one + 1013904223) & MASK
    return zero, (one - zero) & MASK


def recurrence(word, steps):
    intercept, slope = recurrence_coefficients(steps)
    return (intercept + slope * word) & MASK


def trial_metrics(trial, shape):
    p, c = trial["producer_rows"], trial["consumer_rows"]
    seed = trial["seed"]
    check((len(p), len(c)) == (shape["producers"], shape["consumers"]), "CTA counts")
    first = min(row[0] for row in p)
    tail = max(row[2] for row in p)
    consumer = min(row[0] for row in c)
    for i, (start, middle, end, duplicate, word, _sm) in enumerate(p):
        check(0 < start <= middle <= end == duplicate < 2**64 - 1, "producer markers")
        check(word == recurrence(seed ^ i, shape["first"] + shape["tail"]), "producer word")
    for i, (start, before, after, end, word, _sm) in enumerate(c):
        check(0 < start <= before <= after <= end < 2**64 - 1 and after >= tail, "consumer markers")
        check(word == recurrence(seed ^ i ^ 0xA5A5A5A5, shape["prefix"]) ^ p[i][4], "consumer word")
    if trial["port"] == "complete":
        check(consumer >= tail, "full-completion overlap")
    timing = {
        "device_span_ticks": max(row[3] for row in c) - first,
        "producer_span_ticks": tail - first,
        "producer_start_spread_ticks": max(row[0] for row in p) - first,
        "observed_overlap_ticks": tail - consumer,
        "observed_before_last_trigger_mark_ticks": max(row[1] for row in p) - consumer,
    }
    check(all(trial[field] == value for field, value in timing.items()), "saved timing fields")
    return timing, consumer - first


def compare(blocks, base, test):
    comparisons = []
    for block in blocks:
        base_metrics, base_offset, base_host = block[base]
        test_metrics, test_offset, test_host = block[test]
        base_span = base_metrics["device_span_ticks"]
        delta = base_span - test_metrics["device_span_ticks"]
        comparisons.append({
            "ticks_saved": delta,
            "percent_saved": 100 * delta / base_span,
            "earliest_consumer_start_advance_ticks": base_offset - test_offset,
            "host_time_saved_ns": base_host - test_host,
        })
    return {"rounds": comparisons, "medians": {field: median(r[field] for r in comparisons)
                                             for field in comparisons[0]}}


def audit_pdl(path, saved):
    raw = read(path)
    check(raw["status"] == "passed" and raw["seed"] == saved["seed"], path.name)
    rng = Random(raw["seed"])
    slot = iter(raw["trials"])
    lattice = 0
    origin = raw["trials"][0]["producer_rows"][0][0]
    result = {}
    primary = ("launch_order", False)
    for shape in raw["shapes"]:
        blocks = []
        for index in range(-1, raw["rounds"]):
            order = list(ARMS)
            rng.shuffle(order)
            seed = rng.getrandbits(32)
            block = {}
            for port, trigger in order:
                trial = next(slot)
                check((trial["shape"], trial["round"], trial["seed"], trial["port"], trial["trigger"])
                      == (shape["name"], index, seed, port, trigger), f"{path.name} randomization")
                metrics, consumer = trial_metrics(trial, shape)
                for row in trial["producer_rows"] + trial["consumer_rows"]:
                    lattice = gcd(lattice, *(stamp - origin for stamp in row[:4]))
                block[port, trigger] = metrics, consumer, trial["host_span_ns"]
            if index >= 0:
                blocks.append(block)
        controls = saved["shapes"][shape["name"]]
        explicit = compare(blocks, ("programmatic", True), primary)
        implicit = compare(blocks, ("programmatic", False), primary)
        overlap = min(b[primary][0]["observed_overlap_ticks"] for b in blocks)
        serial = max(b["complete", False][0]["observed_overlap_ticks"] for b in blocks)
        trigger_cost = median(b["complete", True][0]["producer_span_ticks"]
                              - b["complete", False][0]["producer_span_ticks"] for b in blocks)
        common = {
            "rounds": len(blocks), "shape": shape, "explicit": explicit, "implicit": implicit,
            "minimum_primary_overlap_ticks": overlap, "maximum_serial_overlap_ticks": serial,
            "full_edge_trigger_minus_plain_producer_span_median_ticks": trigger_cost,
        }
        check(common == controls, f"{path.name} {shape['name']} derived contrasts")
        result[shape["name"]] = {
            **common,
            "port_only_with_trigger": compare(blocks, ("programmatic", True), ("launch_order", True)),
            "trigger_on_launch_order": compare(blocks, primary, ("launch_order", True)),
            "versus_full_completion": compare(blocks, ("complete", False), primary),
        }
    check(next(slot, None) is None and lattice == saved["marker_lattice_ticks"] == 32, path.name)
    return result


def flush(word):
    magnitude = word & (SIGN - 1)
    return word & SIGN if 0 < magnitude < MIN_NORMAL else word


def exact_units(word):
    """Decode a finite binary32 word in units of the minimum subnormal."""
    exponent = (word >> 23) & 255
    check(exponent < 255, "expected a finite operand")
    significand = word & (MIN_NORMAL - 1)
    if exponent:
        significand = (significand + MIN_NORMAL) << (exponent - 1)
    return -significand if word & SIGN else significand


def add_words(left, right):
    total = exact_units(left) + exact_units(right)
    if total == 0:
        return left & right & SIGN
    sign = SIGN if total < 0 else 0
    magnitude = abs(total)
    shift = max(0, magnitude.bit_length() - 24)
    unit = 1 << shift
    significand, remainder = divmod(magnitude, unit)
    significand += int(2 * remainder > unit or (2 * remainder == unit and bool(significand & 1)))
    rounded = significand << shift
    if rounded < MIN_NORMAL:
        return sign | rounded
    exponent = rounded.bit_length() - 23
    check(exponent < 255, "unexpected overflow in archived finite corpus")
    return sign | (exponent << 23) | ((rounded >> (exponent - 1)) - MIN_NORMAL)


def audit_d2(path, mode):
    raw = read(path)
    expected = {}
    for flags in product((False, True), repeat=3):
        flush_src, flush_dst, flush_sum = flags
        name = "+".join(n for n, flag in zip(("source_daz", "destination_daz", "result_ftz"), flags)
                        if flag) or "gradual"
        pattern = []
        for case in raw["cases"]:
            src, dst = case["source_word"], case["destination_word"]
            output = add_words(flush(src) if flush_src else src, flush(dst) if flush_dst else dst)
            pattern.append(flush(output) if flush_sum else output)
        expected[name] = pattern
    check(raw["passed"] and raw["mode"] == mode and raw["model_words"] == expected, path.name)
    smoke = mode == "smoke"
    check(len({tuple(words) for words in expected.values()}) == (1 if smoke else 8), "D2 signatures")
    versions = {
        "smoke": ["8.7"],
        "pilot": ["8.7", "9.3", "9.4", "9.4"],
        "confirm": ["9.4", "9.3", "8.7", "9.4"],
    }[mode]
    check([m["ptx_version"] for m in raw["modules"]] == versions, "D2 module order")
    counts = Counter()
    controls = {"bulk_default", "bulk_noftz", "alu_gradual", "alu_ftz", "red_default", "red_noftz"}
    for index, module in enumerate(raw["modules"]):
        extended = not smoke and index == len(versions) - 1
        check(module["role"] == ("controls" if extended else "main"), "D2 module role")
        methods = module["methods"]
        names = {m["method"] for m in methods}
        check(len(methods) == len(names) and names == (controls if extended else {"bulk_default"}),
              "D2 methods")
        for method in methods:
            word_array = method["result_words"]
            flags = "source_daz+destination_daz+result_ftz" if method["method"] in {
                "alu_ftz", "red_default"} else "gradual"
            check(word_array == expected[flags], f"{path.name}/{method['method']} output")
            matches = [name for name, words in expected.items() if words == word_array]
            check(set(matches) == set(method["matching_models"]), "D2 recorded signature")
            counts[flags] += len(word_array)
    return counts, {(c["source_word"], c["destination_word"]) for c in raw["cases"]}


def main():
    derived = read(ROOT / "results/derived/cycle2/pdl-assessment.json")
    runs = sorted(RAW.glob("pdl-*.json"))
    saved = {run["run"]: run for run in derived["runs"]}
    check({p.name for p in runs} == set(saved), "PDL archive coverage")
    check(tuple(read(path)["seed"] for path in runs if path.name.startswith("pdl-repeat-"))
          == (362601, 362602, 362603, 362604), "PDL frozen seeds")
    all_trials = confirm_trials = 0
    for path in runs:
        shapes = audit_pdl(path, saved[path.name])
        trials = 6 * sum(s["rounds"] + 1 for s in shapes.values())
        all_trials += trials
        frozen = path.name.startswith("pdl-repeat-")
        holdout = path.name == "pdl-holdout-01.json"
        if frozen or holdout:
            confirm_trials += trials
            shape = next(iter(shapes.values())) if holdout else shapes["two-wave-short"]
            for baseline in ("explicit", "implicit"):
                contrast = shape[baseline]
                wins = sum(r["ticks_saved"] > 0 for r in contrast["rounds"])
                check(contrast["medians"]["ticks_saved"] > 64 and contrast["medians"]["percent_saved"] > 5,
                      "PDL frozen numerical margins")
                check(not holdout or wins >= 5, "PDL holdout wins")
                print(path.stem, baseline, contrast["medians"], f"wins={wins}/6")
            check(shape["minimum_primary_overlap_ticks"] > 64, "PDL primary overlap")
            if frozen:
                check(shapes["spare-long"]["minimum_primary_overlap_ticks"] > 64, "PDL overlap control")
            else:
                check(saved[path.name]["seed"] == 2300101, "PDL holdout seed")
                print("Holdout earliest-consumer advances versus explicit:",
                      [r["earliest_consumer_start_advance_ticks"] for r in shape["explicit"]["rounds"]])
            for field in ("port_only_with_trigger", "trigger_on_launch_order", "versus_full_completion"):
                wins = sum(r["ticks_saved"] > 0 for r in shape[field]["rounds"])
                print(path.stem, field, shape[field]["medians"], f"wins={wins}/6")
    check((all_trials, confirm_trials) == (684, 546), "PDL launch counts")
    print(f"PDL: {all_trials} launch records verified, including {confirm_trials} repeat/holdout records.")
    cohorts = {}
    for mode in ("smoke", "pilot", "confirm"):
        counts, cohorts[mode] = audit_d2(RAW / f"d2-{mode}.json", mode)
        print(f"D2 {mode}: {sum(counts.values())} result words verified, {dict(counts)}.")
    check(len(cohorts["pilot"]) == len(cohorts["confirm"]) == 16
          and cohorts["pilot"].isdisjoint(cohorts["confirm"]), "D2 cohort independence")


if __name__ == "__main__":
    main()
