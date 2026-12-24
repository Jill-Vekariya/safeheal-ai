from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from services.diagnosis.mcp_server import SafeHealMCPServer
from services.diagnosis.otel_validator import OTelSpanEvidence, validate_otel_spans
from services.recovery.kubeflow_catalog import (
    ActionName,
    FailureStage,
    RecoveryPolicySpec,
    classify_kubeflow_incident,
    evaluate_policy,
)


def test_crd_and_rbac_manifests_exist() -> None:
    crd = Path("infrastructure/kubernetes/kubeflow/recovery_policy_crd.yaml")
    rbac = Path("infrastructure/kubernetes/kubeflow/action_catalog_rbac.yaml")
    assert crd.exists()
    assert rbac.exists()
    assert "recoverypolicies.safeheal.io" in crd.read_text(encoding="utf-8")
    assert "trainer.kubeflow.org" in rbac.read_text(encoding="utf-8")


def test_classify_pipeline_pod_and_trainjob() -> None:
    pod_incident = classify_kubeflow_incident(
        workload_kind="PipelinePod",
        namespace="kubeflow",
        name="kfp-preprocess-1",
        reason="CrashLoopBackOff",
    )
    assert pod_incident.stage == FailureStage.RUNTIME
    assert pod_incident.recommended_action == ActionName.RESTART_FAILED_POD

    train_incident = classify_kubeflow_incident(
        workload_kind="TrainJob",
        namespace="kubeflow",
        name="llama-finetune-01",
        reason="Stalled",
        stalled_seconds=420,
    )
    assert train_incident.stage == FailureStage.TRAINING
    assert train_incident.recommended_action == ActionName.RETRY_TRAIN_JOB


def test_policy_evaluation_enforces_scope_and_rate_limit() -> None:
    incident = classify_kubeflow_incident(
        workload_kind="TrainJob",
        namespace="kubeflow",
        name="llama-finetune-01",
        reason="Stalled",
        stalled_seconds=360,
    )
    policy = RecoveryPolicySpec(
        target_namespace="kubeflow",
        workload_kind="TrainJob",
        allowed_actions=(ActionName.RETRY_TRAIN_JOB,),
        require_approval=True,
        dry_run=True,
        max_actions_per_hour=2,
    )
    allowed = evaluate_policy(incident, policy, actions_executed_this_hour=1)
    assert allowed.permitted is True
    assert allowed.requires_approval is True
    assert allowed.required_rbac["apiGroup"] == "trainer.kubeflow.org"

    blocked = evaluate_policy(incident, policy, actions_executed_this_hour=2)
    assert blocked.permitted is False


def test_otel_span_validation_fresh_and_stale() -> None:
    now = datetime(2026, 12, 24, 10, 0, 0, tzinfo=timezone.utc)
    fresh_ns = int(now.timestamp() * 1_000_000_000) - 10_000_000_000
    stale_ns = int(now.timestamp() * 1_000_000_000) - 300_000_000_000

    valid_res = validate_otel_spans(
        [
            OTelSpanEvidence(
                trace_id="a" * 32,
                span_id="b" * 16,
                name="trainjob.step",
                status_code="ERROR",
                end_time_unix_nano=fresh_ns,
                attributes={"kubeflow.trainjob.name": "llama-finetune-01"},
            )
        ],
        now=now,
        expected_workload="llama-finetune-01",
    )
    assert valid_res.valid is True
    assert valid_res.matched_workload == "llama-finetune-01"

    stale_res = validate_otel_spans(
        [
            OTelSpanEvidence(
                trace_id="a" * 32,
                span_id="b" * 16,
                name="trainjob.step",
                status_code="ERROR",
                end_time_unix_nano=stale_ns,
                attributes={"kubeflow.trainjob.name": "llama-finetune-01"},
            )
        ],
        now=now,
        expected_workload="llama-finetune-01",
    )
    assert stale_res.valid is False


def test_mcp_server_readonly_tools() -> None:
    server = SafeHealMCPServer()
    listed = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tool_names = {t["name"] for t in listed["result"]["tools"]}
    assert "diagnose_kubeflow_workload" in tool_names
    assert "validate_otel_evidence" in tool_names
    assert "list_enrolled_actions" in tool_names
    assert "evaluate_recovery_policy" in tool_names

    called = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "diagnose_kubeflow_workload",
                "arguments": {
                    "workload_kind": "PipelinePod",
                    "namespace": "kubeflow",
                    "name": "kfp-step-2",
                    "reason": "OOMKilled",
                },
            },
        }
    )
    payload = called["result"]["content"][0]["json"]
    assert payload["stage"] == "runtime"
    assert payload["recommended_action"] == "inspect_resource_limits"
