"""Bounded two-task KFP trial on the ephemeral lab cluster only."""
import json
import os
import subprocess
import time
import urllib.request

import kfp

HOST = "http://127.0.0.1:18888"


def fetch(run_id):
    url = f"{HOST}/apis/v2beta1/runs/{run_id}"
    with urllib.request.urlopen(url, timeout=10) as response:
        return json.load(response)


def pods(run_id):
    raw = subprocess.check_output(
        ["kubectl", "-n", "kubeflow", "get", "pods", "-o", "json"], timeout=20
    )
    result = []
    for pod in json.loads(raw)["items"]:
        meta = pod["metadata"]
        if run_id not in (meta.get("labels") or {}).values():
            continue
        for container in pod["spec"]["containers"]:
            if container["name"] != "main":
                continue
            statuses = pod["status"].get("containerStatuses", [])
            for status in statuses:
                if status["name"] != "main":
                    continue
                state = status["state"]
                part = state.get("waiting") or state.get("terminated") or {}
                image = container["image"]
                if image.startswith("registry.invalid/"):
                    role = "missing-image"
                elif "python:3.12-slim" in image:
                    role = "healthy-control"
                else:
                    continue
                result.append((role, part.get("reason", "other")))
    return sorted(result)


def trial():
    context = subprocess.check_output(["kubectl", "config", "current-context"], text=True)
    if not os.environ.get("KUBECONFIG") or not context.strip().startswith("kind-sh-kfp-"):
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
        details = data.get("run_details") or data.get("runDetails") or {}
        tasks = details.get("task_details") or details.get("taskDetails") or []
        summary = []
        for task in tasks:
            name = task.get("task_name") or task.get("taskName")
            message = task.get("lifecycle_message") or task.get("lifecycleMessage") or ""
            if name in ("healthy-control", "missing-image"):
                summary.append((name, task.get("state"), bool(message)))
        observed = pods(run.run_id)
        current = [data.get("state"), sorted(summary), observed]
        if current != previous:
            print(json.dumps({"seconds": round(time.monotonic()-started),
                              "run_tasks_pods": current, "task_count": len(tasks)}), flush=True)
            previous = current
        healthy = any(t[:2] == ("healthy-control", "SUCCEEDED") for t in summary)
        blocked = any(n == "missing-image" and r in ("ErrImagePull", "ImagePullBackOff")
                      for n, r in observed)
        if healthy and blocked:
            print("Control succeeded and independent image pull failure observed.")
            return
        time.sleep(8)
    raise SystemExit("Inconclusive: both independent signals required within 300s")


if __name__ == "__main__":
    trial()
