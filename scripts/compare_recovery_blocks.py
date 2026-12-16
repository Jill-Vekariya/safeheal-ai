"""Compare the rule and AI arms in a saved SafeHeal trial CSV, offline."""

import argparse
import csv
import hashlib
import io
import json
import math
import statistics
from pathlib import Path


ARMS = ("rule_policy", "ai_policy")
REQUIRED = {"block", "arm", "status", "eligible", "censored", "recovery_seconds", "restricted_seconds"}


def _flag(value):
    if value.lower() not in {"true", "false"}:
        raise ValueError(f"Invalid trial flag: {value!r}")
    return value.lower() == "true"


def _trial_result(row, horizon):
    censored = _flag(row["censored"])
    restricted = float(row["restricted_seconds"])
    if not math.isfinite(restricted) or not 0 <= restricted <= horizon:
        raise ValueError("Restricted time must be within the declared horizon")
    if censored:
        if row["recovery_seconds"] or restricted != horizon:
            raise ValueError("A censored row must have no observed recovery and equal the horizon")
    elif float(row["recovery_seconds"]) != restricted:
        raise ValueError("A recovered row must have matching observed and restricted times")
    return not censored, restricted


def compare(rows, horizon):
    if not math.isfinite(horizon) or horizon <= 0:
        raise ValueError("Horizon must be positive and finite")

    blocks = {}
    for row in rows:
        if any(row.get(key) is None for key in REQUIRED):
            raise ValueError("Incomplete trial CSV row")
        block = int(row["block"])
        arm = row["arm"]
        if block < 1 or arm not in (*ARMS, "native"):
            raise ValueError("Invalid block or arm")
        group = blocks.setdefault(block, {})
        if arm in group:
            raise ValueError(f"Duplicate arm {arm} in block {block}")
        group[arm] = row

    outcomes = dict.fromkeys(("both_recovered", "rule_only", "ai_only", "neither_recovered"), 0)
    paired = []
    excluded = []
    for block, group in sorted(blocks.items()):
        unavailable = []
        for arm in ARMS:
            row = group.get(arm)
            if row is None or row["status"] != "observed" or not _flag(row["eligible"]):
                unavailable.append(arm)
        if unavailable:
            excluded.append({"block": block, "unavailable_arms": unavailable})
            continue

        rule_recovered, rule_seconds = _trial_result(group["rule_policy"], horizon)
        ai_recovered, ai_seconds = _trial_result(group["ai_policy"], horizon)
        outcome = {
            (True, True): "both_recovered",
            (True, False): "rule_only",
            (False, True): "ai_only",
            (False, False): "neither_recovered",
        }[(rule_recovered, ai_recovered)]
        outcomes[outcome] += 1
        paired.append({
            "block": block,
            "outcome": outcome,
            "ai_minus_rule_restricted_seconds": ai_seconds - rule_seconds,
        })

    differences = [row["ai_minus_rule_restricted_seconds"] for row in paired]
    return {
        "horizon_seconds": horizon,
        "blocks_in_csv": len(blocks),
        "paired_blocks": len(paired),
        "excluded_blocks": excluded,
        "recovery_outcomes": outcomes,
        "rule_faster_blocks": sum(delta > 0 for delta in differences),
        "ai_faster_blocks": sum(delta < 0 for delta in differences),
        "equal_restricted_time_blocks": sum(delta == 0 for delta in differences),
        "mean_ai_minus_rule_restricted_seconds": statistics.mean(differences) if differences else None,
        "pairs": paired,
        "scope": "Descriptive replay of eligible saved pairs. A censored time is capped at the horizon.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=Path, required=True)
    parser.add_argument("--horizon-seconds", type=float, required=True)
    args = parser.parse_args()
    try:
        data = args.trials.read_bytes()
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
        if not REQUIRED.issubset(reader.fieldnames or ()):
            raise ValueError("Trial CSV is missing required columns")
        result = compare(reader, args.horizon_seconds)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    result["trials_sha256"] = hashlib.sha256(data).hexdigest()
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
