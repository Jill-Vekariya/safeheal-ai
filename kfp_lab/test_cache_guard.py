"""Regression tests for the read-only KFP pipeline comparison."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

import yaml

from kfp_lab.cache_guard import main


def pipeline(**outputs):
    return {
        "schemaVersion": "2.1.0",
        "pipelineInfo": {"name": "cache-check"},
        "root": {"dag": {"tasks": {"emit": {
            "componentRef": {"name": "comp-emit"},
            "cachingOptions": {"enableCache": True},
        }}}},
        "components": {"comp-emit": {
            "executorLabel": "exec-emit",
            "outputDefinitions": {"parameters": {
                key: {"parameterType": kind} for key, kind in outputs.items()
            }},
        }},
        "deploymentSpec": {"executors": {"exec-emit": {"container": {
            "image": "busybox", "args": ["private-argument"],
        }}}},
    }


def options(spec):
    return spec["root"]["dag"]["tasks"]["emit"]["cachingOptions"]


class ContractTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.before = pipeline(flag="STRING")
        self.after = pipeline(flag="BOOLEAN")

    def check(self, expected, raw=None):
        old, new = self.root / "old.json", self.root / "new.yaml"
        old.write_text(json.dumps(self.before), encoding="utf-8")
        new.write_text(raw if raw is not None else yaml.safe_dump(self.after, sort_keys=False),
                       encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([str(old), str(new)])
        self.assertEqual(code, expected, err.getvalue())
        self.assertNotIn("private-", out.getvalue() + err.getvalue())
        if expected == 2:
            self.assertFalse(out.getvalue())
            self.assertTrue(err.getvalue())
            return
        self.assertFalse(err.getvalue())
        return json.loads(out.getvalue())

    def test_string_to_boolean(self):
        result = self.check(1)
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["changes"], [
            {"component": "comp-emit", "output": "flag", "cache": "automatic",
             "before": "STRING", "after": "BOOLEAN"}
        ])

    def test_order_does_not_matter(self):
        self.before = pipeline(flag="STRING", other="BOOLEAN")
        self.after = pipeline(other="BOOLEAN", flag="STRING")
        self.assertEqual(self.check(0)["status"], "unchanged")

    def test_rename_is_removal_and_addition(self):
        self.after = pipeline(label="STRING")
        rows = self.check(1)["changes"]
        self.assertEqual([(r["output"], r["before"], r["after"]) for r in rows],
                         [("flag", "STRING", None), ("label", None, "STRING")])

    def test_disabled_and_omitted_caching(self):
        options(self.after)["enableCache"] = False
        self.assertEqual(self.check(0)["status"], "no-overlap")
        del self.after["root"]["dag"]["tasks"]["emit"]["cachingOptions"]
        self.assertEqual(self.check(0)["before_only"], 1)

    def test_custom_keys(self):
        for spec in (self.before, self.after):
            options(spec)["cacheKey"] = "private-shared"
        self.assertEqual(self.check(1)["changes"][0]["cache"], "custom")
        options(self.after)["cacheKey"] = "private-new"
        result = self.check(0)
        self.assertEqual((result["compared"], result["after_only"]), (0, 1))

    def test_repeated_task_and_nested_dag(self):
        tasks = self.after["root"]["dag"]["tasks"]
        tasks["again"] = tasks["emit"]
        self.after["components"]["inner"] = self.after["root"]
        self.after["root"] = {"dag": {"tasks": {"call": {"componentRef": {"name": "inner"}}}}}
        self.assertEqual(self.check(1)["compared"], 1)

    def test_unused_component(self):
        self.after["components"]["unused"] = pipeline(flag="STRING")["components"]["comp-emit"]
        self.assertEqual(self.check(1)["after_only"], 0)

    def test_different_pipeline(self):
        self.after["pipelineInfo"]["name"] = "different"
        self.check(2)

    def test_cycle(self):
        self.after["components"]["comp-emit"] = self.after["root"]
        self.check(2)

    def test_missing_component(self):
        self.after["components"].clear()
        self.check(2)

    def test_missing_type(self):
        self.after["components"]["comp-emit"]["outputDefinitions"]["parameters"]["flag"] = {}
        self.check(2)

    def test_cache_must_be_boolean(self):
        options(self.after)["enableCache"] = "false"
        self.check(2)

    def test_invalid_files(self):
        for raw in ("private-data: [", "---\n{}\n---\n{}", "[]", "null",
                    "schemaVersion: 2.1.0\n" + yaml.safe_dump(self.after)):
            with self.subTest(raw=raw[:10]):
                self.check(2, raw)


if __name__ == "__main__":
    unittest.main()
