import pytest

from scripts.compare_recovery_blocks import compare


def trial(block, arm, recovered_in=None, status="observed"):
    return {
        "block": str(block),
        "arm": arm,
        "status": status,
        "eligible": "True",
        "censored": str(recovered_in is None),
        "recovery_seconds": "" if recovered_in is None else str(recovered_in),
        "restricted_seconds": str(90 if recovered_in is None else recovered_in),
    }


def test_counts_paired_outcomes_and_retains_unobserved_blocks():
    rows = [
        trial(1, "ai_policy"), trial(1, "rule_policy", 10),
        trial(2, "rule_policy", 16), trial(2, "ai_policy", 12),
        trial(3, "rule_policy"), trial(3, "ai_policy"),
        trial(4, "ai_policy", 20), trial(4, "rule_policy"),
        trial(5, "rule_policy", 15), trial(5, "ai_policy", status="not_run"),
        trial(6, "native"),
    ]
    result = compare(reversed(rows), 90)
    assert result["recovery_outcomes"] == {
        "both_recovered": 1, "rule_only": 1, "ai_only": 1, "neither_recovered": 1,
    }
    assert result["paired_blocks"] == 4
    assert result["rule_faster_blocks"] == 1
    assert result["ai_faster_blocks"] == 2
    assert result["equal_restricted_time_blocks"] == 1
    assert result["mean_ai_minus_rule_restricted_seconds"] == 1.5
    assert result["excluded_blocks"] == [
        {"block": 5, "unavailable_arms": ["ai_policy"]},
        {"block": 6, "unavailable_arms": ["rule_policy", "ai_policy"]},
    ]


def test_rejects_duplicate_arm():
    row = trial(1, "rule_policy", 10)
    with pytest.raises(ValueError, match="Duplicate"):
        compare([row, row], 90)


@pytest.mark.parametrize("overrides", [
    {"restricted_seconds": "89"},
    {"restricted_seconds": "nan"},
    {"recovery_seconds": "12"},
])
def test_rejects_inconsistent_censored_measurement(overrides):
    with pytest.raises(ValueError, match="censored|Restricted"):
        compare([trial(1, "rule_policy", 10), {**trial(1, "ai_policy"), **overrides}], 90)


def test_no_eligible_pair_does_not_report_zero_time():
    result = compare([trial(1, "rule_policy", 10)], 90)
    assert result["paired_blocks"] == 0
    assert result["mean_ai_minus_rule_restricted_seconds"] is None
