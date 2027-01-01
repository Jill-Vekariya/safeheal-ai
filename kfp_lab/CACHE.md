# Check local cache reuse before changing a pipeline

A component writes the text `false`. When the output changes from a string to
a Boolean, a cached string can still satisfy a Python `if` condition. The same
bytes read as Boolean `False` skip that branch. This experiment follows
[Kubeflow Pipelines issue #17027](https://github.com/kubeflow/pipelines/issues/17027).

## Compare your own files

Use Python 3.11+ with PyYAML 6 installed. From the SafeHeal repository root run

```bash
python -m kfp_lab.cache_guard previous.yaml candidate.yaml
```

Supply two single-document KFP v2 pipeline specifications in YAML or JSON.
The comparison reads files locally. It never runs a component, connects to a
cluster, clears the cache or calls the recovery controller.

| Exit | JSON status | Meaning |
|---|---|---|
| 0 | `unchanged` | The compared declarations match. Check unmatched counts for partial coverage. |
| 0 | `no-overlap` | No comparable cache-enabled container components. No compatibility conclusion. |
| 1 | `review` | At least one named output was added, removed or changed type. Review cache reuse. |
| 2 | No JSON | Input could not be compared. Check stderr and the pipeline files. |

The checker traverses reachable DAGs in two versions of the same named
pipeline. It groups container tasks by component reference and cache key,
including the automatic key case. Multiple uses of one pair count once.
`before_only` and `after_only` count unmatched pairs. Custom key values,
commands, arguments and environment variables stay out of the report.
Output names are included. A null type denotes a missing output.

This is a conservative comparison of declarations. Actual cache hits also
depend on SDK behavior, inputs, commands, images and cache location. A command
change may cause a miss even when this check flags a difference. Disabled tasks,
importers, artifact schemas, renamed components, cross-pipeline reuse and
multi-document packages are outside its scope. The checker expects the
compiler's camelCase fields and does not validate the entire KFP schema.

## Reproduce the behavior without a cluster

Use an isolated environment. The second command needs a new directory.
Only the Docker launch is replaced by a file writer. The SDK compiles both
pipelines and runs the real local cache and output reader.

```bash
python -m pip install kfp==2.18.3 docker==7.2.0
python -m kfp_lab.cache_example out/cache-pair
python -m kfp_lab.cache_guard out/cache-pair/before.yaml out/cache-pair/before.yaml
python -m kfp_lab.cache_guard out/cache-pair/before.yaml out/cache-pair/after.yaml
```

The final command intentionally exits 1. Look for `comp-emit`, output `flag`,
changing from `STRING` to `BOOLEAN`. The [diagnostic workflow](../.github/workflows/kfp-audit.yml)
checks both exit codes and adds the result to the GitHub Actions summary.

On KFP 2.18.3 with Python 3.13.3 on Windows, the shared cache returned
`'false'` (str). A fresh cache root returned `False` (bool), and repeating
the Boolean pipeline reused that correct result. The example accepts SDKs
that already recompute on a type change. It requires the fresh-root control
to execute exactly once across two calls.

To separate versions, give the changed pipeline a new `cache_root` in
`local.init` or disable local caching while verifying the change. If you
supply an explicit cache key, version it when its output contract changes.
Keep previous caches intact for comparison.

Run the offline regression tests with `python -m unittest -v kfp_lab.test_cache_guard`.
This SafeHeal experiment was developed with OpenAI Codex. It is independent
of the upstream SDK implementation.
