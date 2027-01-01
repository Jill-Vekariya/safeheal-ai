"""Bounded two-task KFP trial on the ephemeral lab cluster only."""
import json
import os
import subprocess
import time
import urllib.request

import kfp

from observe import failed_executors, observed, pod_rows, task_rows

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
            retry_trial(client)
            return
        time.sleep(8)
    raise SystemExit("Inconclusive: both independent signals required within 300s")


def retry_trial(client):
    retry = client.create_run_from_pipeline_package(
        "safeheal-retry.yaml", arguments={}, experiment_name="safeheal-kfp",
        enable_caching=False,
    )
    started = time.monotonic()
    attempts = set()
    previous = None
    while time.monotonic() - started < 240:
        data = fetch(retry.run_id)
        if (data.get("run_id") or data.get("runId")) != retry.run_id:
            raise ValueError("KFP retry run mismatch")
        attempts.update(failed_executors(resources("pods"), resources("workflows.argoproj.io"),
                                         retry.run_id))
        current = (data.get("state"), len(attempts))
        if previous != current:
            print(json.dumps({"seconds": round(time.monotonic() - started),
                              "retry_pods": current}), flush=True)
            previous = current
        if current == ("FAILED", 2):
            print("Retry evidence: two distinct failed executors and one failed run.")
            return
        time.sleep(3)
    raise SystemExit("Inconclusive: expected two distinct failed executor pods and a failed run")


if __name__ == "__main__":
    trial()
