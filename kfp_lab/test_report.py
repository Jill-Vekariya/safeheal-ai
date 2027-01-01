import json
import unittest
from unittest.mock import patch

from .report import CASES, render, summarize


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.cases = json.loads(CASES.read_bytes())
        self.results = [x["expected"] for x in self.cases]

    def test_contract(self):
        rows, counts = summarize(self.cases, self.results)
        self.assertEqual(len(rows), 20)
        self.assertEqual(counts["unmatched_evidence"], 6)
        self.assertEqual(rows[0][1], "runtime")
        self.assertEqual(rows[5][1], "provisioning")

    @patch("kfp_lab.report.classify_kubeflow_incident")
    def test_no_catalog_call_for_unmatched_pod(self, classify):
        summarize(self.cases[2:3], self.results[2:3])
        classify.assert_not_called()

    def test_reject_partial_and_reordered_output(self):
        for invalid in ([], self.results[1:], self.results[::-1]):
            with self.assertRaises(ValueError):
                render(self.cases, invalid)

    def test_no_identifiers_or_raw_messages(self):
        self.cases[0]["name"] = "<script>example</script>"
        self.cases[0]["task"]["lifecycle_message"] = "private details"
        reports = render(self.cases, self.results)
        self.assertNotIn("<script>example", reports[".html"])
        for output in reports.values():
            self.assertNotIn("private details", output)
            self.assertNotIn("run-A", output)
