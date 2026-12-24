from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from services.diagnosis.otel_validator import OTelSpanEvidence, validate_otel_spans
from services.recovery.kubeflow_catalog import (
    ACTION_CATALOG,
    ActionName,
    RecoveryPolicySpec,
    classify_kubeflow_incident,
    evaluate_policy,
)


class SafeHealMCPServer:
    """Read-only Model Context Protocol (MCP) server for SafeHeal diagnosis."""

    SERVER_INFO = {
        "name": "safeheal-mcp",
        "version": "0.1.0",
    }

    TOOLS = [
        {
            "name": "diagnose_kubeflow_workload",
            "description": "Read-only classification of Kubeflow PipelinePod, TrainJob, or Deployment failures.",
            "inputSchema": {
                "type": "object",
                "required": ["workload_kind", "namespace", "name", "reason"],
                "properties": {
                    "workload_kind": {"type": "string"},
                    "namespace": {"type": "string"},
                    "name": {"type": "string"},
                    "reason": {"type": "string"},
                    "stalled_seconds": {"type": "integer", "default": 0},
                },
            },
        },
        {
            "name": "validate_otel_evidence",
            "description": "Validate freshness and error corroboration of OpenTelemetry spans.",
            "inputSchema": {
                "type": "object",
                "required": ["spans"],
                "properties": {
                    "spans": {"type": "array"},
                    "max_age_seconds": {"type": "integer", "default": 120},
                    "expected_workload": {"type": "string"},
                },
            },
        },
        {
            "name": "list_enrolled_actions",
            "description": "List actions in the SafeHeal action catalog with their RBAC scopes.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "evaluate_recovery_policy",
            "description": "Dry-run evaluation of an incident against a RecoveryPolicy without mutating cluster state.",
            "inputSchema": {
                "type": "object",
                "required": ["incident", "policy"],
                "properties": {
                    "incident": {"type": "object"},
                    "policy": {"type": "object"},
                    "actions_executed_this_hour": {"type": "integer", "default": 0},
                },
            },
        },
    ]

    def handle_request(self, request: dict[str, Any]) -> dict[str, Any]:
        req_id = request.get("id")
        method = request.get("method")
        params = request.get("params") or {}

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "serverInfo": self.SERVER_INFO,
                    "capabilities": {"tools": {}},
                },
            }

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": self.TOOLS},
            }

        if method == "tools/call":
            tool_name = params.get("name")
            arguments = params.get("arguments") or {}
            try:
                output = self._dispatch_tool(tool_name, arguments)
            except (KeyError, ValueError) as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": str(exc)},
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "json", "json": output}]},
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Unsupported method: {method}"},
        }

    def _dispatch_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "diagnose_kubeflow_workload":
            incident = classify_kubeflow_incident(
                workload_kind=args["workload_kind"],
                namespace=args["namespace"],
                name=args["name"],
                reason=args["reason"],
                stalled_seconds=int(args.get("stalled_seconds", 0)),
            )
            data = asdict(incident)
            data["stage"] = incident.stage.value
            data["recommended_action"] = incident.recommended_action.value
            return data

        if name == "validate_otel_evidence":
            spans = [
                OTelSpanEvidence(
                    trace_id=s["trace_id"],
                    span_id=s["span_id"],
                    name=s["name"],
                    status_code=s["status_code"],
                    end_time_unix_nano=int(s["end_time_unix_nano"]),
                    attributes=dict(s.get("attributes") or {}),
                )
                for s in args["spans"]
            ]
            result = validate_otel_spans(
                spans,
                now=datetime.now(timezone.utc),
                max_age_seconds=int(args.get("max_age_seconds", 120)),
                expected_workload=args.get("expected_workload"),
            )
            return asdict(result)

        if name == "list_enrolled_actions":
            return {
                "actions": [
                    {
                        "name": action.name.value,
                        "description": action.description,
                        "mutating": action.mutating,
                        "rbac": {
                            "apiGroup": action.api_group,
                            "resource": action.resource,
                            "verbs": list(action.verbs),
                        },
                        "supported_workloads": list(action.supported_workloads),
                    }
                    for action in ACTION_CATALOG.values()
                ]
            }

        if name == "evaluate_recovery_policy":
            inc_args = args["incident"]
            pol_args = args["policy"]
            incident = classify_kubeflow_incident(
                workload_kind=inc_args["workload_kind"],
                namespace=inc_args["namespace"],
                name=inc_args["name"],
                reason=inc_args["reason"],
                stalled_seconds=int(inc_args.get("stalled_seconds", 0)),
            )
            policy = RecoveryPolicySpec(
                target_namespace=pol_args["target_namespace"],
                workload_kind=pol_args["workload_kind"],
                allowed_actions=tuple(ActionName(a) for a in pol_args["allowed_actions"]),
                require_approval=bool(pol_args.get("require_approval", True)),
                dry_run=bool(pol_args.get("dry_run", True)),
                max_actions_per_hour=int(pol_args.get("max_actions_per_hour", 3)),
            )
            decision = evaluate_policy(
                incident,
                policy,
                actions_executed_this_hour=int(args.get("actions_executed_this_hour", 0)),
            )
            data = asdict(decision)
            data["action"] = decision.action.value
            return data

        raise ValueError(f"Unknown tool: {name}")
