# Evidence log

## What the run showed

On January 1, 2027, the KFP task API and Kubernetes reported different aspects
of an image pull failure. The control finished successfully while the missing
image was still being retried. No recovery was authorized.

[Run 53119226139](https://github.com/Jill-Vekariya/safeheal-ai/actions/runs/53119226139)
used SafeHeal commit `77969cf`, SDK 2.18.0, kind v0.33.0 and KFP 2.18.3
(`3259527236d844d9eab651672adac784b121ce9c`). Times are rounded seconds after
the submission call returned. Polling was approximately every eight seconds.
Only changed observations were logged.

| Seconds | Control task | Control reason | Missing-image task | Missing-image reason |
|---:|---|---|---|---|
| 0 | No match | No match | No match | No match |
| 8 | No match | No match | No match | No match |
| 33 | RUNNING | Other | RUNNING | Other |
| 41 | RUNNING | Completed | RUNNING | ErrImagePull |
| 57 | SUCCEEDED | Completed | RUNNING | ImagePullBackOff |

The control had completed at the 41-second observation. The next recorded change
showed KFP success. The actual transition time is unknown. The observer saw no
lifecycle message field for either task. Pending image pulls can recover. This
does not prove a stale terminal state. The cluster deletion was confirmed in the log.

## Why the first trial was inconclusive

[Run 53118987797](https://github.com/Jill-Vekariya/safeheal-ai/actions/runs/53118987797)
saw pod signals but matched zero workload tasks in the five-minute window.
The observer looked for task_name. The pinned API uses display_name.
The corrected observer also scopes pods by namespace, run label or workflow
ownership. The original failed trial remains in the record. It was an observer
failure and is excluded from any inference about KFP reliability.

## Offline regression evidence

[Run 53119619999](https://github.com/Jill-Vekariya/safeheal-ai/actions/runs/53119619999)
exercised the Go checker at `bc8c827`. It recorded 96.6% Go statement coverage,
323,718 fuzz executions in five seconds, and 20 matching fixture verdicts.
Ten fixture cases withheld classification. The expected verdicts are part
of the test design. They do not establish a real-world precision estimate.

## Follow-up for a maintainer discussion

A useful next experiment for [#14989](https://github.com/kubeflow/pipelines/issues/14989)
would capture a missing executor registration, then let the task retry before
the old workflow failure arrives. Observe both task histories across the retry.
The key question is which persisted identity establishes current ownership after
registration fails. A test should prove that the original failure is preserved
without changing the state of a newer successful attempt. Confirm the remaining
scope against current upstream code before proposing a patch.

## Retry investigation

[Run 53119798288](https://github.com/Jill-Vekariya/safeheal-ai/actions/runs/53119798288)
observed only one failed executor UID despite a configured retry count of one.
[Run 53120556213](https://github.com/Jill-Vekariya/safeheal-ai/actions/runs/53120556213)
sampled more often and compared Kubernetes with Argo. At 31 seconds KFP reported
FAILED, with one failed pod UID and one failed Argo executor. Neither trial
met the original two-attempt requirement. Both clusters were deleted.

The original compiled pipeline supplied maxRetryCount but omitted the trigger
policy. The pinned deployment inherits OnError. The next experiment retains
the original workload as a control and explicitly selects OnFailure for the
two-attempt test. A third workload tests successful recovery. See the
[runbook](README.md) for acceptance criteria and each workflow's job summary
for measured counts.

## Verified retry outcomes

[Run 53125380868](https://github.com/Jill-Vekariya/safeheal-ai/actions/runs/53125380868)
on January 1, 2027 passed all three conditions at commit `e73c54a`.
Kubernetes and Argo independently reported these counts for the same attempts.

| Workload | Failed / successful pod UIDs | Failed / successful Argo nodes | Final KFP state |
|---|---:|---:|---|
| Inherited OnError | 1 / 0 | 1 / 0 | FAILED |
| Explicit OnFailure, always fails | 2 / 0 | 2 / 0 | FAILED |
| Explicit OnFailure, succeeds on retry | 1 / 1 | 1 / 1 | SUCCEEDED |

At 38 seconds, Kubernetes already showed both terminated executors for each
explicit retry case. Argo still showed only the first failure and KFP reported
RUNNING. At 41 seconds, both cases agreed across all three sources. This
illustrates why an intermediate mismatch needs another observation. The sample
interval cannot establish the exact propagation delay. The workflow deleted
the disposable cluster after verification.
