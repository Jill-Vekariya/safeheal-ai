"""Extract low-cardinality, run-scoped measurements from KFP and pod API data."""
from collections import Counter

ROLES = {"healthy-control", "missing-image"}
BLOCKED = {"ImagePullBackOff", "ErrImagePull"}
RUN_KEY = "pipeline/runid"


def task_rows(data, run_id):
    if not run_id or (data.get("run_id") or data.get("runId")) != run_id:
        raise ValueError("KFP run mismatch")
    details = data.get("run_details") or data.get("runDetails") or {}
    tasks = details.get("task_details") or details.get("taskDetails") or []
    result = []
    for task in tasks:
        parent = task.get("run_id") or task.get("runId")
        if parent and parent != run_id:
            continue
        name = task.get("display_name") or task.get("displayName")
        if name not in ROLES:
            continue
        message = task.get("lifecycle_message", task.get("lifecycleMessage"))
        result.append((name, task.get("state") or "UNKNOWN",
                       "unavailable" if message is None else "present" if message else "empty"))
    return sorted(result), len(tasks)


def scoped(meta, run_id):
    labels = meta.get("labels") or {}
    return (meta.get("namespace") == "kubeflow" and bool(run_id)
            and any(labels.get(k) == run_id for k in
                    (RUN_KEY, "pipelines.kubeflow.org/runid", "pipelines.kubeflow.org/run-id")))


def executor_rows(items, workflows, run_id):
    owners = {w["metadata"]["uid"] for w in workflows if scoped(w["metadata"], run_id)}
    for pod in items:
        meta = pod["metadata"]
        if meta.get("namespace") != "kubeflow":
            continue
        labels = meta.get("labels") or {}
        if any(labels[k] != run_id for k in (RUN_KEY, "pipelines.kubeflow.org/runid",
                                            "pipelines.kubeflow.org/run-id") if k in labels):
            continue
        if not scoped(meta, run_id) and not any(
            o.get("kind") == "Workflow" and o.get("uid") in owners
            for o in meta.get("ownerReferences", [])
        ):
            continue
        containers = [c for c in pod["spec"]["containers"] if c["name"] == "main"]
        if len(containers) != 1:
            continue
        image = containers[0]["image"]
        if image == "registry.invalid/safeheal/missing:v1":
            role = "missing-image"
        elif image in ("python:3.12-slim", "docker.io/library/python:3.12-slim"):
            role = "python-executor"
        else:
            continue
        for status in pod["status"].get("containerStatuses", []):
            if status["name"] == "main":
                state = status["state"]
                reason = (state.get("waiting") or {}).get("reason")
                if reason not in BLOCKED:
                    reason = (state.get("terminated") or {}).get("reason") or "other"
                yield role, reason, meta.get("uid"), (state.get("terminated") or {}).get("exitCode")


def pod_rows(items, workflows, run_id):
    return sorted((role, reason) for role, reason, _, _ in executor_rows(items, workflows, run_id))


def failed_executors(items, workflows, run_id):
    return {uid for role, _, uid, code in executor_rows(items, workflows, run_id)
            if role == "python-executor" and uid and isinstance(code, int) and code > 0}


def observed(tasks, pods):
    counts = Counter(row[0] for row in tasks)
    missing = [reason for role, reason in pods if role == "missing-image"]
    return (counts["healthy-control"] == 1 and counts["missing-image"] <= 1
            and any(row[:2] == ("healthy-control", "SUCCEEDED") for row in tasks)
            and len(missing) == 1 and missing[0] in BLOCKED)


class RetryEvidence:
    """Keep pod and Argo counts independent. Repeated snapshots add no attempts."""

    EXPECTED = {
        # run state, failed executor count, successful executor count
        "inherited": ("FAILED", 1, 0),
        "retry": ("FAILED", 2, 0),
        "recovery": ("SUCCEEDED", 1, 1),
    }

    def __init__(self, name, run_id):
        if name not in self.EXPECTED or not run_id:
            raise ValueError("Invalid experiment")
        self.name, self.run_id = name, run_id
        self.seen = set()
        self.failed = set()
        self.completed = set()
        self.failed_nodes = set()
        self.completed_nodes = set()
        self.state = None

    def update(self, data, workflows, pods):
        if (data.get("run_id") or data.get("runId")) != self.run_id:
            raise ValueError("KFP retry run mismatch")
        self.state = data.get("state")
        for role, _, uid, code in executor_rows(pods, workflows, self.run_id):
            if role != "python-executor" or not uid:
                continue
            self.seen.add(uid)
            if type(code) is int and code >= 0:
                (self.failed if code else self.completed).add(uid)
        for workflow in workflows:
            if not scoped(workflow["metadata"], self.run_id):
                continue
            for node in (workflow.get("status", {}).get("nodes") or {}).values():
                if (node.get("type") != "Pod" or not node.get("id")
                        or "executor" not in node.get("displayName", "")):
                    continue
                if node.get("phase") == "Failed":
                    self.failed_nodes.add(node["id"])
                elif node.get("phase") == "Succeeded":
                    self.completed_nodes.add(node["id"])
        return {"run_state": self.state, "observed_uids": len(self.seen),
                "failed_uids": len(self.failed), "successful_uids": len(self.completed),
                "failed_argo": len(self.failed_nodes), "successful_argo": len(self.completed_nodes)}

    def matches(self):
        state, failed, succeeded = self.EXPECTED[self.name]
        return (self.state == state and len(self.seen) == failed + succeeded
                and not self.failed.intersection(self.completed)
                and not self.failed_nodes.intersection(self.completed_nodes)
                and len(self.failed) == len(self.failed_nodes) == failed
                and len(self.completed) == len(self.completed_nodes) == succeeded)
