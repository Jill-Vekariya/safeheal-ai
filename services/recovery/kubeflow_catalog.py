from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class FailureStage(str, Enum):
    PROVISIONING = "provisioning"
    RUNTIME = "runtime"
    NODE = "node"
    TRAINING = "training"
    UNKNOWN = "unknown"


class ActionName(str, Enum):
    SCALE_DEPLOYMENT = "scale_deployment"
    RESTART_FAILED_POD = "restart_failed_pod"
    RETRY_TRAIN_JOB = "retry_train_job"
    INSPECT_RESOURCE_LIMITS = "inspect_resource_limits"


@dataclass(frozen=True)
class ActionDefinition:
    name: ActionName
    description: str
    mutating: bool
    api_group: str
    resource: str
    verbs: tuple[str, ...]
    supported_workloads: tuple[str, ...]


@dataclass(frozen=True)
class WorkloadIncident:
    workload_kind: str
    namespace: str
    name: str
    reason: str
    stage: FailureStage
    recommended_action: ActionName
    evidence_summary: str


@dataclass(frozen=True)
class RecoveryPolicySpec:
    target_namespace: str
    workload_kind: str
    allowed_actions: tuple[ActionName, ...]
    require_approval: bool = True
    dry_run: bool = True
    max_actions_per_hour: int = 3
    freshness_window_seconds: int = 120


@dataclass(frozen=True)
class PolicyDecision:
    permitted: bool
    action: ActionName
    dry_run: bool
    requires_approval: bool
    reason: str
    required_rbac: dict[str, Any] = field(default_factory=dict)


ACTION_CATALOG: dict[ActionName, ActionDefinition] = {
    ActionName.SCALE_DEPLOYMENT: ActionDefinition(
        name=ActionName.SCALE_DEPLOYMENT,
        description="Scale a Deployment from 0 replicas back to 1 replica.",
        mutating=True,
        api_group="apps",
        resource="deployments/scale",
        verbs=("get", "patch"),
        supported_workloads=("Deployment",),
    ),
    ActionName.RESTART_FAILED_POD: ActionDefinition(
        name=ActionName.RESTART_FAILED_POD,
        description="Delete a failed Kubeflow Pipelines pod so the controller recreates it.",
        mutating=True,
        api_group="",
        resource="pods",
        verbs=("get", "delete"),
        supported_workloads=("PipelinePod",),
    ),
    ActionName.RETRY_TRAIN_JOB: ActionDefinition(
        name=ActionName.RETRY_TRAIN_JOB,
        description="Trigger a bounded retry on a stalled or failed Kubeflow TrainJob.",
        mutating=True,
        api_group="trainer.kubeflow.org",
        resource="trainjobs",
        verbs=("get", "patch"),
        supported_workloads=("TrainJob",),
    ),
    ActionName.INSPECT_RESOURCE_LIMITS: ActionDefinition(
        name=ActionName.INSPECT_RESOURCE_LIMITS,
        description="Read-only inspection of pod resource requests, limits, and events.",
        mutating=False,
        api_group="",
        resource="pods",
        verbs=("get", "list"),
        supported_workloads=("Deployment", "PipelinePod", "TrainJob"),
    ),
}

POD_LIFECYCLE_MAP: dict[str, tuple[FailureStage, ActionName]] = {
    "ImagePullBackOff": (FailureStage.PROVISIONING, ActionName.INSPECT_RESOURCE_LIMITS),
    "ErrImagePull": (FailureStage.PROVISIONING, ActionName.INSPECT_RESOURCE_LIMITS),
    "Unschedulable": (FailureStage.PROVISIONING, ActionName.INSPECT_RESOURCE_LIMITS),
    "CrashLoopBackOff": (FailureStage.RUNTIME, ActionName.RESTART_FAILED_POD),
    "OOMKilled": (FailureStage.RUNTIME, ActionName.INSPECT_RESOURCE_LIMITS),
    "NodeLost": (FailureStage.NODE, ActionName.RESTART_FAILED_POD),
    "Preempted": (FailureStage.NODE, ActionName.RESTART_FAILED_POD),
}


def classify_kubeflow_incident(
    workload_kind: str,
    namespace: str,
    name: str,
    reason: str,
    stalled_seconds: int = 0,
) -> WorkloadIncident:
    if workload_kind == "TrainJob":
        if reason in {"Stalled", "WorkerFailed", "BackoffLimitExceeded"} or stalled_seconds >= 300:
            return WorkloadIncident(
                workload_kind=workload_kind,
                namespace=namespace,
                name=name,
                reason=reason or "Stalled",
                stage=FailureStage.TRAINING,
                recommended_action=ActionName.RETRY_TRAIN_JOB,
                evidence_summary=f"TrainJob {namespace}/{name} entered {reason} (stalled {stalled_seconds}s).",
            )
        return WorkloadIncident(
            workload_kind=workload_kind,
            namespace=namespace,
            name=name,
            reason=reason,
            stage=FailureStage.UNKNOWN,
            recommended_action=ActionName.INSPECT_RESOURCE_LIMITS,
            evidence_summary=f"TrainJob {namespace}/{name} reported {reason}; read-only inspection selected.",
        )

    if workload_kind == "PipelinePod":
        stage, action = POD_LIFECYCLE_MAP.get(
            reason, (FailureStage.UNKNOWN, ActionName.INSPECT_RESOURCE_LIMITS)
        )
        return WorkloadIncident(
            workload_kind=workload_kind,
            namespace=namespace,
            name=name,
            reason=reason,
            stage=stage,
            recommended_action=action,
            evidence_summary=f"PipelinePod {namespace}/{name} failed at {stage.value} stage with {reason}.",
        )

    return WorkloadIncident(
        workload_kind=workload_kind,
        namespace=namespace,
        name=name,
        reason=reason,
        stage=FailureStage.RUNTIME,
        recommended_action=ActionName.SCALE_DEPLOYMENT
        if workload_kind == "Deployment" and reason == "ScaledToZero"
        else ActionName.INSPECT_RESOURCE_LIMITS,
        evidence_summary=f"{workload_kind} {namespace}/{name} reported {reason}.",
    )


def evaluate_policy(
    incident: WorkloadIncident,
    policy: RecoveryPolicySpec,
    actions_executed_this_hour: int = 0,
) -> PolicyDecision:
    action_def = ACTION_CATALOG[incident.recommended_action]
    rbac_info = {
        "apiGroup": action_def.api_group,
        "resource": action_def.resource,
        "verbs": list(action_def.verbs),
    }

    if incident.namespace != policy.target_namespace:
        return PolicyDecision(
            permitted=False,
            action=incident.recommended_action,
            dry_run=policy.dry_run,
            requires_approval=policy.require_approval,
            reason=f"Namespace {incident.namespace!r} does not match policy target {policy.target_namespace!r}.",
            required_rbac=rbac_info,
        )

    if incident.workload_kind != policy.workload_kind:
        return PolicyDecision(
            permitted=False,
            action=incident.recommended_action,
            dry_run=policy.dry_run,
            requires_approval=policy.require_approval,
            reason=f"Workload kind {incident.workload_kind!r} does not match policy kind {policy.workload_kind!r}.",
            required_rbac=rbac_info,
        )

    if incident.recommended_action not in policy.allowed_actions:
        return PolicyDecision(
            permitted=False,
            action=incident.recommended_action,
            dry_run=policy.dry_run,
            requires_approval=policy.require_approval,
            reason=f"Action {incident.recommended_action.value!r} is not enrolled in RecoveryPolicy.",
            required_rbac=rbac_info,
        )

    if incident.workload_kind not in action_def.supported_workloads:
        return PolicyDecision(
            permitted=False,
            action=incident.recommended_action,
            dry_run=policy.dry_run,
            requires_approval=policy.require_approval,
            reason=f"Action {incident.recommended_action.value!r} does not support {incident.workload_kind!r}.",
            required_rbac=rbac_info,
        )

    if action_def.mutating and actions_executed_this_hour >= policy.max_actions_per_hour:
        return PolicyDecision(
            permitted=False,
            action=incident.recommended_action,
            dry_run=policy.dry_run,
            requires_approval=policy.require_approval,
            reason="Hourly rate limit reached for RecoveryPolicy.",
            required_rbac=rbac_info,
        )

    return PolicyDecision(
        permitted=True,
        action=incident.recommended_action,
        dry_run=policy.dry_run,
        requires_approval=policy.require_approval and action_def.mutating,
        reason="Action permitted by RecoveryPolicy.",
        required_rbac=rbac_info,
    )
