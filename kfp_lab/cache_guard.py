"""Compare cached container output declarations in two KFP v2 pipeline files."""
import argparse
import json
from pathlib import Path
import sys

import yaml


class ContractError(ValueError):
    """Invalid or unsupported pipeline structure."""


class _Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep=deep)
        if len(result) != len(node.value):
            raise ContractError("duplicate mapping keys")
        return result


def mapping(value):
    if not isinstance(value, dict):
        raise ContractError("expected a mapping")
    return value


def name(value):
    if not isinstance(value, str) or not value.strip():
        raise ContractError("expected a nonempty string")
    return value


def read(path):
    with path.open(encoding="utf-8") as stream:
        spec = mapping(yaml.load(stream, Loader=_Loader))
    if not name(spec.get("schemaVersion")).startswith("2."):
        raise ContractError("expected schemaVersion 2.x")
    pipeline = name(mapping(spec.get("pipelineInfo")).get("name"))
    components = mapping(spec.get("components"))
    executors = mapping(mapping(spec.get("deploymentSpec")).get("executors"))
    contracts = {}
    visited = set()
    active = set()

    def visit(dag):
        tasks = mapping(mapping(dag).get("tasks"))
        if not tasks:
            raise ContractError("empty DAG")
        for task in tasks.values():
            ref = name(mapping(mapping(task).get("componentRef")).get("name"))
            component = mapping(components.get(ref))
            if "dag" in component:
                if ref in active:
                    raise ContractError("cyclic component reference")
                if ref not in visited:
                    active.add(ref)
                    visit(component["dag"])
                    active.remove(ref)
                    visited.add(ref)
                continue
            executor = mapping(executors.get(name(component.get("executorLabel"))))
            if "container" not in executor:
                if "importer" in executor:
                    continue
                raise ContractError("unsupported executor")
            mapping(executor["container"])
            options = mapping(task.get("cachingOptions", {}))
            enabled = options.get("enableCache", False)
            key = options.get("cacheKey", "")
            if type(enabled) is not bool or not isinstance(key, str):
                raise ContractError("invalid caching options")
            if not enabled:
                continue
            outputs = mapping(component.get("outputDefinitions", {}))
            parameters = mapping(outputs.get("parameters", {}))
            contracts[ref, key] = {
                name(field): name(mapping(definition).get("parameterType"))
                for field, definition in parameters.items()
            }

    visit(mapping(spec.get("root")).get("dag"))
    return pipeline, contracts


def compare(before, after):
    old_name, old = read(before)
    new_name, new = read(after)
    if old_name != new_name:
        raise ContractError("expected two versions of the same pipeline")
    shared = old.keys() & new.keys()
    changes = []
    for ref, key in sorted(shared):
        left, right = old[ref, key], new[ref, key]
        for field in sorted(left.keys() | right.keys()):
            if left.get(field) != right.get(field):
                changes.append({
                    "component": ref, "output": field,
                    "before": left.get(field), "after": right.get(field),
                    "cache": "custom" if key else "automatic",
                })
    return {
        "status": "review" if changes else "unchanged" if shared else "no-overlap",
        "compared": len(shared), "before_only": len(old.keys() - shared),
        "after_only": len(new.keys() - shared), "changes": changes,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args(argv)
    try:
        report = compare(args.before, args.after)
    except ContractError as error:
        print(f"Cannot compare pipelines: {error}", file=sys.stderr)
        return 2
    except (OSError, UnicodeError, yaml.YAMLError, RecursionError):
        # Parser errors may include snippets of the supplied pipeline.
        print("Cannot read pipeline. Supply a single KFP v2 YAML or JSON document per file.",
              file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return int(bool(report["changes"]))


if __name__ == "__main__":
    sys.exit(main())
