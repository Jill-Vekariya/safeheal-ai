# Matched recovery outcome audit

Replay the retained CPU-model study's rule and AI arms from the recorded trial table:

```sh
python scripts/compare_recovery_blocks.py --trials evidence/day9/analysis-ci-cpu-40206671248/trials.csv --horizon-seconds 90
python -m pytest -q tests/test_compare_recovery_blocks.py
```

The CLI writes JSON to stdout and includes the input CSV's SHA-256. It compares eligible observed trials within the same block, keeps missing and ineligible blocks visible, and checks that censored rows use the declared horizon. Use `scripts/reproduce.py --output <fresh-directory>` for the separate verification that regenerates metrics from retained raw evidence.

In the saved five-block cohort the fixed rule recovered by 90 seconds in all five blocks. The AI arm recovered in two. Both arms recovered in two blocks, only the rule recovered in three, and the rule had the lower restricted time in all five. The paired mean AI-minus-rule restricted time was **45.83 seconds**. For a censored trial, the cap records the observation boundary. Its actual recovery time is unknown.

These are descriptive results on the one action-eligible scale-zero fixture. A future locked diagnosis study needs benign controls and ambiguous cases with error and abstention rates by class. Live recovery trials should preserve the existing independent controller, its allowlisted action, and separate recovery and diagnosis outcomes.

See the [retained trial table](../evidence/day9/analysis-ci-cpu-40206671248/trials.csv) and [research report](RESEARCH_REPORT.md).
