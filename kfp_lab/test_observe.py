import unittest

from .observe import RetryEvidence, failed_executors, observed, pod_rows, task_rows


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.workflow = {"metadata": {"namespace": "kubeflow", "uid": "wf-123",
                                     "labels": {"pipeline/runid": "run-1"}}}
        self.pod = {
            "metadata": {"namespace": "kubeflow", "ownerReferences": [
                {"kind": "Workflow", "uid": "wf-123"}]},
            "spec": {"containers": [{"name": "main", "image": "registry.invalid/safeheal/missing:v1"}]},
            "status": {"containerStatuses": [
                {"name": "main", "state": {"waiting": {"reason": "ImagePullBackOff"}}}]},
        }
        self.run = {"run_id": "run-1", "run_details": {"task_details": [
            {"display_name": "healthy-control", "state": "SUCCEEDED"}]}}

    def pods(self):
        return pod_rows([self.pod], [self.workflow], "run-1")

    def test_scoped_signals(self):
        rows, count = task_rows(self.run, "run-1")
        self.assertEqual(count, 1)
        self.assertEqual(rows[0][2], "unavailable")
        self.assertTrue(observed(rows, self.pods()))
        self.assertFalse(observed(rows * 2, self.pods()))
        self.assertFalse(observed(rows, self.pods() * 2))

    def test_reject_other_run(self):
        with self.assertRaises(ValueError):
            task_rows(self.run, "other")
        self.pod["metadata"]["labels"] = {"pipeline/runid": "other"}
        self.assertEqual(self.pods(), [])

    def test_wrong_owner(self):
        self.workflow["metadata"]["uid"] = "unrelated"
        self.assertEqual(self.pods(), [])

    def test_wrong_namespace(self):
        self.pod["metadata"]["namespace"] = "other"
        self.assertEqual(self.pods(), [])

    def test_ignore_sidecar_and_old_state(self):
        status = self.pod["status"]["containerStatuses"][0]
        status["name"] = "sidecar"
        self.assertEqual(self.pods(), [])
        status["name"] = "main"
        status["lastState"] = status.pop("state")
        status["state"] = {"running": {}}
        self.assertFalse(observed(task_rows(self.run, "run-1")[0], self.pods()))

    def test_camel_case_and_no_raw_diagnostics(self):
        data = {"runId": "run-1", "runDetails": {"taskDetails": [
            {"displayName": "missing-image", "state": "RUNNING", "lifecycleMessage": "raw data"}]}}
        self.assertEqual(task_rows(data, "run-1"), ([("missing-image", "RUNNING", "present")], 1))

    def test_failed_pods_are_unique_and_run_scoped(self):
        self.pod["metadata"]["uid"] = "u1"
        self.pod["spec"]["containers"][0]["image"] = "python:3.12-slim"
        state = {"terminated": {"exitCode": 17, "reason": "Error"}}
        self.pod["status"]["containerStatuses"][0]["state"] = state
        items = [self.pod, self.pod]
        self.assertEqual(failed_executors(items, [self.workflow], "run-1"), {"u1"})
        self.assertFalse(failed_executors(items, [self.workflow], "other"))
        state["terminated"]["exitCode"] = 0
        self.assertFalse(failed_executors(items, [self.workflow], "run-1"))


class RetryEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.workflow = {"metadata": {"namespace": "kubeflow", "uid": "wf",
                                     "labels": {"pipeline/runid": "trial"}},
                         "status": {"nodes": {}}}

    def sample(self, evidence, uid, code, state="FAILED", argo=True):
        if argo:
            self.workflow["status"]["nodes"][uid] = {
                "id": "argo-" + uid, "displayName": "executor(0)", "type": "Pod",
                "phase": "Failed" if code else "Succeeded",
            }
        pod = {
            "metadata": {"uid": uid, "namespace": "kubeflow",
                         "ownerReferences": [{"kind": "Workflow", "uid": "wf"}]},
            "spec": {"containers": [{"name": "main", "image": "python:3.12-slim"}]},
            "status": {"containerStatuses": [
                {"name": "main", "state": {"terminated": {"exitCode": code}}}]},
        }
        evidence.update({"run_id": "trial", "state": state}, [self.workflow], [pod])

    def test_repeated_first_attempt_is_not_a_retry(self):
        evidence = RetryEvidence("retry", "trial")
        for _ in range(3):
            self.sample(evidence, "first", 17)
        self.assertFalse(evidence.matches())
        self.sample(evidence, "second", 17)
        self.assertTrue(evidence.matches())

    def test_inherited_has_its_own_contract(self):
        evidence = RetryEvidence("inherited", "trial")
        self.sample(evidence, "first", 17)
        self.assertTrue(evidence.matches())
        self.sample(evidence, "second", 17)
        self.assertFalse(evidence.matches())

    def test_recovery_needs_distinct_success_and_terminal_run(self):
        evidence = RetryEvidence("recovery", "trial")
        self.sample(evidence, "first", 17, "RUNNING")
        self.sample(evidence, "second", 0, "RUNNING")
        self.assertFalse(evidence.matches())
        self.sample(evidence, "second", 0, "SUCCEEDED")
        self.assertTrue(evidence.matches())

    def test_no_double_count_across_sources(self):
        evidence = RetryEvidence("retry", "trial")
        self.sample(evidence, "first", 17)
        self.sample(evidence, "second", 17, argo=False)
        self.assertFalse(evidence.matches())

    def test_conflicting_reports_on_one_uid(self):
        evidence = RetryEvidence("recovery", "trial")
        self.sample(evidence, "first", 17)
        self.sample(evidence, "first", 0, "SUCCEEDED")
        self.assertFalse(evidence.matches())

    def test_other_run_rejected(self):
        with self.assertRaises(ValueError):
            RetryEvidence("retry", "trial").update({"runId": "other"}, [], [])
