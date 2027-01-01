"""Bounded two-task KFP trial on the ephemeral lab cluster only."""
import json
import os
import subprocess
import time
import urllib.request

import kfp

from observe import executor_rows, observed, pod_rows, scoped, task_rows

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
    seen = set()
    previous = None
    while time.monotonic() - started < 240:
        data = fetch(retry.run_id)
        if (data.get("run_id") or data.get("runId")) != retry.run_id:
            raise ValueError("KFP retry run mismatch")
        workflows = resources("workflows.argoproj.io")
        rows = list(executor_rows(resources("pods"), workflows, retry.run_id))
        for role, _, uid, code in rows:
            if role == "python-executor" and uid:
                seen.add(uid)
                if isinstance(code, int) and code > 0:
                    attempts.add(uid)
        # The Argo status survives pod garbage collection. Never add its count
        # to the pod UID count, since both sources can describe the same try.
        nodes = [n for w in workflows if scoped(w["metadata"], retry.run_id)
                 for n in (w.get("status", {}).get("nodes") or {}).values()
                 if n.get("type") == "Pod" and "executor" in n.get("displayName", "")]
        failed_nodes = {n["id"] for n in nodes if n.get("id") and n.get("phase") == "Failed"}
        current = (data.get("state"), len(attempts), len(seen), len(failed_nodes))
        if previous != current:
            print(json.dumps({"seconds": round(time.monotonic() - started),
                              "run_state": current[0], "failed_uids": len(attempts),
                              "observed_uids": len(seen), "failed_argo_executors": len(failed_nodes)}), flush=True)
            previous = current
        if current[0] == "FAILED" and len(attempts) == len(seen) == 2:
            print("Retry evidence: two distinct failed executors and one failed run.")
            return
        time.sleep(0.5 if len(attempts) < 2 else 2)
    raise SystemExit("Inconclusive: expected two distinct failed executor pods and a failed run")


if __name__ == "__main__":
    trial()
