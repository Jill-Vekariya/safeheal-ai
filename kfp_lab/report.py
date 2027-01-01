"""Generate a synthetic regression report from the Go checker's ordered output."""
import argparse
from collections import Counter
from html import escape
import json
from pathlib import Path

from services.recovery.kubeflow_catalog import classify_kubeflow_incident


CASES = Path(__file__).with_name("synthetic.json")
WITHHELD = {"unmatched_evidence", "insufficient_identity", "wait_for_observation", "out_of_scope"}


def summarize(cases, results):
    if not cases or not isinstance(results, list) or len(cases) != len(results):
        raise ValueError("one verdict required per case")
    rows = []
    counts = Counter()
    for case, result in zip(cases, results, strict=True):
        if result != case["expected"]:
            raise ValueError("unexpected result or reordered output")
        executor = case["executor"]
        stage = "withheld"
        if result not in WITHHELD:
            if executor["phase"] == "Succeeded":
                stage = "completed"
            else:
                incident = classify_kubeflow_incident(
                    workload_kind="PipelinePod", namespace=executor["namespace"],
                    name=executor["task_id"], reason=executor["reason"],
                )
                stage = incident.stage.value
        rows.append((case["name"], stage, result))
        counts[result] += 1
    return rows, counts


def render(cases, results):
    rows, counts = summarize(cases, results)
    held = sum(counts[key] for key in WITHHELD)
    title = "SafeHeal / Kubeflow Pipelines"
    summary = f"{len(rows)} synthetic checks matched expectations. {held} diagnoses withheld."
    intro = "Fixture regression only. No cluster measurements or recovery actions."
    md = [f"## {title}", "", summary, "", intro, "",
          "| Scenario | Stage | Verdict |", "|---|---|---|"]
    table = []
    for name, stage, result in rows:
        md.append(f"| {escape(name)} | {stage} | {result} |")
        table.append(f'<tr data-stage="{escape(stage)}"><td>{escape(name)}</td>'
                     f'<td>{escape(stage)}</td><td><code>{escape(result)}</code></td></tr>')
    metrics = ["# HELP safeheal_kfp_fixture_cases Number of synthetic cases per verdict.",
               "# TYPE safeheal_kfp_fixture_cases gauge"]
    metrics += [f'safeheal_kfp_fixture_cases{{verdict="{k}"}} {n}' for k, n in sorted(counts.items())]
    html = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><style>
body{{font:16px/1.5 system-ui;background:#f2f6fa;color:#172d46;max-width:960px;margin:4% auto;padding:1rem}}
h1{{font-size:clamp(22px,4vw,34px)}}strong{{color:#006d65}}div{{overflow:auto}}
table{{width:100%;background:white;border-collapse:collapse}}
th,td{{text-align:left;padding:12px;border-bottom:1px solid #d5e1ed}}
th{{color:white;background:#122f50}}tr[data-stage=withheld]{{background:#fff4db}}
select{{font:inherit;margin:1rem;padding:6px}}code{{font-size:14px}}
</style><h1>{title}</h1><strong>{summary}</strong><p>{intro}</p>
<label>Stage<select id="filter"><option value="">All</option>
{''.join('<option>'+escape(x)+'</option>' for x in sorted(set(r[1] for r in rows)))}</select></label>
<div><table><thead><tr><th>Scenario</th><th>Stage</th><th>Verdict</th></tr></thead>
<tbody>{''.join(table)}</tbody></table></div>
<script>document.querySelector('select').onchange = function() {{
for (const row of document.querySelectorAll('tbody tr')) {{
row.hidden = !!this.value && row.dataset.stage !== this.value
}}
}}</script></html>"""
    return {".md": "\n".join(md) + "\n", ".html": html, ".prom": "\n".join(metrics) + "\n"}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("verdicts", type=Path)
    p.add_argument("prefix", type=Path)
    args = p.parse_args()
    outputs = render(json.loads(CASES.read_bytes()), json.loads(args.verdicts.read_bytes()))
    for suffix, contents in outputs.items():
        args.prefix.with_suffix(suffix).write_text(contents, encoding="utf-8")
    print(outputs[".md"])
