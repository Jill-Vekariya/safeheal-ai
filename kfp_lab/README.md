# Kubeflow Pipelines reliability lab

**Can a pipeline task still appear healthy when its executor fails?** This lab measures
two parts of that question separately. The live experiment observes the KFP API
and Kubernetes on an isolated kind cluster. An offline checker tests how SafeHeal
should handle incomplete or delayed observations across attempts.

The lab never calls the SafeHeal recovery controller. The live workload deliberately
requests one unavailable image. Run it only on the disposable cluster created by
the wrapper. The Go checker and the report need no network, model or credentials.

[Compare cached output types](CACHE.md) across two compiled KFP pipelines and reproduce a string-to-Boolean cache mismatch without a cluster.

## Replay a real observation

Open [the interactive timeline](../docs/demo/kfp.html) locally in a browser. It
replays [one recorded run](https://github.com/Jill-Vekariya/safeheal-ai/actions/runs/53119226139)
without connecting to a cluster. The [evidence notes](RESULTS.md) explain the
sample times and the earlier inconclusive trial.

## Run the checks

From the repository root on Linux or macOS, with Go 1.23+ and Python 3.12:

```bash
mkdir -p out
(cd kfp_lab/audit && go test -race -cover ./... && go vet ./... && go build -o ../../out/audit .)
./out/audit < kfp_lab/synthetic.json > out/verdicts.json
python -m unittest kfp_lab.test_observe kfp_lab.test_report -v
python -m kfp_lab.report out/verdicts.json out/summary
```

Open **out/summary.html** to filter by stage. The same calculation writes a Markdown
table and a Prometheus text file. The gauge counts synthetic cases for each verdict.
It carries no run IDs, pod IDs or raw Kubernetes messages. CI includes the Markdown
table in the job summary. The fixture suite is a regression contract, not an estimate
of accuracy on production workloads.

### Interpreting the checker

| Input evidence | Interpretation |
|---|---|
| One or more identity fields missing | Withhold judgment. This includes an executor whose registration never persisted. |
| Namespace, run, task, attempt or pod UID differs | Ignore the unrelated observation even if its message looks convincing. |
| Current observation window still open | Wait for fresh task state before flagging a discrepancy. |
| Latest executor explicitly OOMKilled but task still RUNNING | Investigate stale state. Exit code 137 alone is insufficient. |
| Pending pod with an image or scheduling warning | Check whether the diagnostic is visible. A warning alone does not establish terminal failure. |
| Successful current executor and successful task with an old warning | Flag the warning for review. Preserve earlier attempts as history. |

The Go program consumes one JSON array on standard input. It returns an ordered
array of verdicts. Exit status 1 means a declared expectation differed. Status 2
indicates an input or output error. Without expectations, inspect each verdict.
The optional expected field is checked only after classification. To test this,
change just the first task state from RUNNING to FAILED in a copy of the fixture.

The input contract assumes a trusted collector supplies both identities independently
and records whether the observation window has elapsed. The lab cannot reconstruct
missing ownership. Do not manufacture matching IDs from display names. The live
sibling test never invents attempt IDs or feeds guesses to the Go checker.
Only the bounded fixture report invokes SafeHeal's existing incident classifier,
and only to obtain a stage after evidence checks. No action is authorized.

## Run the live experiment

Use a disposable Linux machine with Docker, kubectl, kind v0.33.0, Git, curl and
Python 3.12. The public-repository workflow uses a standard GitHub-hosted runner.
It does not upload raw cluster resources.

```bash
python -m venv .venv-kfp
source .venv-kfp/bin/activate
python -m pip install kfp==2.18.0
(cd kfp_lab && python pipeline.py)
bash kfp_lab/cluster.sh
```

The wrapper creates its own kubeconfig, starts kind, installs the KFP 2.18.3
standalone manifests and forwards the API on a private loopback port.
It deletes its named cluster on exit. If the process is forcibly killed, inspect
`kind get clusters` for the specific sh-kfp- name printed by that invocation.

The compiled pipeline has independent healthy-control and missing-image tasks.
Caching is disabled. The observer samples the run, workflows and pods about every
eight seconds for up to five minutes. It requires a unique successful control
and an image-pull failure from the test run. It rejects an ambiguous pair and
ignores sidecars and previous container states. This measures symptom isolation.
A missing lifecycle field is recorded as unavailable. This API version does not
justify inferring that a user saw a warning in the UI.

## Why one configured retry can mean one or two attempts

The [controller defaults](https://github.com/kubeflow/pipelines/blob/3259527236d844d9eab651672adac784b121ce9c/manifests/kustomize/third-party/argo/base/workflow-controller-configmap-patch.yaml)
set OnError. The [KFP compiler](https://github.com/kubeflow/pipelines/blob/3259527236d844d9eab651672adac784b121ce9c/backend/src/v2/compiler/argocompiler/container.go)
leaves an unspecified policy to the deployment. A process exiting with an error
is a workload failure, so the explicit OnFailure arm is essential.

After the sibling test, the runner submits three independent runs with one
configured retry each. These are the predeclared expectations for this deployment.

| Case | Workload | Policy | Failed / successful executors | Final KFP state |
|---|---|---|---|---|
| inherited | Always exits 17 | Inherit OnError | 1 / 0 | FAILED |
| retry | Always exits 17 | OnFailure | 2 / 0 | FAILED |
| recovery | Exits 17 unless KFP_RETRY_INDEX is 1 | OnFailure | 1 / 1 | SUCCEEDED |

The observer polls for up to four minutes and filters each run separately.
A case passes only if Kubernetes pod UID counts and Argo executor node counts
agree with the expected outcomes, and KFP reports the expected terminal state.
The two counts describe the same attempts. They must never be added. The
observer does not claim a one-to-one join between Argo IDs and pod UIDs.
A nonzero launcher status alone cannot confirm the user process exit code.
An environment without the pinned retry-index variable cannot pass the recovery
case by treating a missing index as success.

This measures retry behavior. The synthetic delayed callback checks remain
separate from the live tests. No late callback is injected into a live backend.

## Upstream context and limits

- [Design #13517](https://github.com/kubeflow/pipelines/pull/13517) and
  [task matching #15009](https://github.com/kubeflow/pipelines/pull/15009) explain
  why checking only a pod or task name is unreliable.
- [Issue #14989](https://github.com/kubeflow/pipelines/issues/14989) describes a
  specific follow-up when registration and finalization both fail. The offline
  guard refuses to guess. A live reproduction of this outage needs independent
  workflow identity and a controlled retry. The sibling experiment does not
  reproduce that bug.
- Review [missing executor registration #15733](https://github.com/kubeflow/pipelines/pull/15733)
  and [retry fencing #16807](https://github.com/kubeflow/pipelines/pull/16807)
  before working on upstream changes. The lab targets a pinned release and
  makes no claim about those proposals or the current main branch.
- [KFP 2.18.3 API](https://github.com/kubeflow/pipelines/blob/2.18.3/backend/api/v2beta1/run.proto)
  defines the task fields used for this pinned release. Recheck the schema before
  comparing a new release with this baseline.

This is an independent SafeHeal experiment developed with OpenAI Codex. It is
not a Kubeflow contribution or a GSoC project. Before proposing an upstream
change, inspect current tests, reproduce the behavior at a pinned revision,
and discuss the smallest useful failing case with maintainers. Follow the
[Kubeflow AI policy](https://www.kubeflow.org/docs/about/ai_policy/).
