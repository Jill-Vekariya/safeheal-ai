"""Bounded sibling and retry trials on the ephemeral lab cluster only."""
import json
import os
import subprocess
import time
import urllib.request

import kfp

from observe import RetryEvidence, observed, pod_rows, task_rows

HOST = f"http://127.0.0.1:{int(os.environ.get('SAFEHEAL_KFP_PORT', '0'))}"


def fetch(run_id):
    url = f"{HOST}/apis/v2beta1/runs/{run_id}"
    with urllib.request.urlopen(url, timeout=10) as response:
        return json.load(response)


def resources(kind):
    raw = subprocess.check_output(
        ["kubectl", "-n", "kubeflow", "get", kind, "-o", "json"], timeout=20
    )
    return json.loads(raw)["items"]


def trial():
    context = subprocess.check_output(["kubectl", "config", "current-context"], text=True)
    if (not os.environ.get("KUBECONFIG") or not os.environ.get("SAFEHEAL_KFP_PORT")
            or not context.strip().startswith("kind-sh-kfp-")):
        raise SystemExit("Requires the disposable cluster wrapper")
    client = kfp.Client(host=HOST, namespace="kubeflow")
    run = client.create_run_from_pipeline_package(
        "safeheal-attribution.yaml", arguments={}, experiment_name="safeheal-kfp",
        enable_caching=False,
    )
    started = time.monotonic()
    previous = None
    while time.monotonic() - started < 300:
        data = fetch(run.run_id)
        tasks, count = task_rows(data, run.run_id)
        workflows = resources("workflows.argoproj.io")
        pods = resources("pods")
        signals = pod_rows(pods, workflows, run.run_id)
        current = [data.get("state"), tasks, signals]
        if current != previous:
            print(json.dumps({"seconds": round(time.monotonic() - started),
                              "run_tasks_pods": current, "task_count": count,
                              "workflow_count": len(workflows), "pod_count": len(pods)}), flush=True)
            previous = current
        if observed(tasks, signals):
            print("Control succeeded and independent image pull failure observed.")
            retry_trials(client)
            return
        time.sleep(8)
    raise SystemExit("Inconclusive: both independent signals required within 300s")


def write_summary(trials):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as out:
        print("## KFP retry experiment\n", file=out)
        print("Each pair counts failures / successes. Each pod UID is counted once.\n", file=out)
        print("| Case | Executor pods | Argo nodes | Evidence |", file=out)
        print("|---|---|---|---|", file=out)
        for e in trials:
            print(f"| {e.name} | {len(e.failed)} / {len(e.completed)} | "
                  f"{len(e.failed_nodes)} / {len(e.completed_nodes)} | "
                  f"{'Matched' if e.matches() else 'Inconclusive'} |", file=out)


def retry_trials(client):
    trials = {}
    for name in ("inherited", "retry", "recovery"):
        run = client.create_run_from_pipeline_package(
            f"safeheal-{name}.yaml", arguments={}, experiment_name="safeheal-kfp",
            enable_caching=False,
        )
        if not run.run_id or run.run_id in trials:
            raise ValueError("Expected three distinct run IDs")
        trials[run.run_id] = RetryEvidence(name, run.run_id)

    started = time.monotonic()
    previous = {}
    while time.monotonic() - started < 240:
        workflows = resources("workflows.argoproj.io")
        pods = resources("pods")
        for run_id, evidence in trials.items():
            current = evidence.update(fetch(run_id), workflows, pods)
            if previous.get(run_id) != current:
                print(json.dumps({"seconds": round(time.monotonic() - started),
                                  "case": evidence.name, **current}), flush=True)
                previous[run_id] = current
        if all(e.matches() for e in trials.values()):
            write_summary(trials.values())
            print("Verified inherited policy, exhausted retry and successful recovery.")
            return
        time.sleep(1)
    write_summary(trials.values())
    failed = [e.name for e in trials.values() if not e.matches()]
    raise SystemExit(f"Inconclusive retry evidence after 240s for {failed}")


if __name__ == "__main__":
    trial()
