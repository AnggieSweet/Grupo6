"""Automated runner for versioned evaluation dataset (evals/dataset_v1.json) authenticated via Google OAuth 2.0."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any

import httpx

from app.llm_google_oauth import acquire_google_oauth_credentials

ROOT_DIR = Path(__file__).resolve().parent.parent
DATASET_PATH = ROOT_DIR / "evals" / "dataset_v1.json"
REPORT_PATH = ROOT_DIR / "evals" / "latest_eval_report.json"


def resolve_oauth_bearer_token(explicit_token: str | None = None) -> str:
    """Resolve active Google OAuth 2.0 Bearer token (or explicit override if provided)."""
    if explicit_token:
        return explicit_token
    creds = acquire_google_oauth_credentials()
    if not creds.token:
        raise RuntimeError("No se pudo obtener token Google OAuth 2.0.")
    return creds.token


def run_evaluation_suite(base_url: str, oauth_token: str | None = None) -> dict[str, Any]:
    """Execute all versioned test cases against the active FastAPI service using Google OAuth 2.0."""
    token = resolve_oauth_bearer_token(oauth_token)
    dataset = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    headers = {"Authorization": f"Bearer {token}"}
    case_results: list[dict[str, Any]] = []
    passed_count = 0

    with httpx.Client(base_url=base_url, timeout=150.0) as client:
        for case in dataset["cases"]:
            cid = case["case_id"]
            expected = case["expected"]
            resp = client.post("/api/v1/query", json=case["request"], headers=headers)
            assertions: list[dict[str, Any]] = []

            http_ok = resp.status_code == 200
            assertions.append({"check": "http_200", "passed": http_ok, "actual": resp.status_code})
            body = resp.json() if http_ok else {}

            if "status" in expected:
                assertions.append(
                    {
                        "check": "status",
                        "passed": body.get("status") == expected["status"],
                        "expected": expected["status"],
                        "actual": body.get("status"),
                    }
                )
            if "selected_route" in expected:
                assertions.append(
                    {
                        "check": "selected_route",
                        "passed": body.get("selected_route") == expected["selected_route"],
                        "expected": expected["selected_route"],
                        "actual": body.get("selected_route"),
                    }
                )
            if "stop_condition" in expected:
                assertions.append(
                    {
                        "check": "stop_condition",
                        "passed": body.get("stop_condition") == expected["stop_condition"],
                        "expected": expected["stop_condition"],
                        "actual": body.get("stop_condition"),
                    }
                )
            if "min_react_steps" in expected:
                actual_steps = len(body.get("react_steps", []))
                assertions.append(
                    {
                        "check": "min_react_steps",
                        "passed": actual_steps >= expected["min_react_steps"],
                        "expected": f">={expected['min_react_steps']}",
                        "actual": actual_steps,
                    }
                )
            if "max_react_steps" in expected:
                actual_steps = len(body.get("react_steps", []))
                assertions.append(
                    {
                        "check": "max_react_steps",
                        "passed": actual_steps <= expected["max_react_steps"],
                        "expected": f"<={expected['max_react_steps']}",
                        "actual": actual_steps,
                    }
                )
            if expected.get("requires_a2a"):
                assertions.append(
                    {
                        "check": "a2a_delegation_present",
                        "passed": body.get("a2a_delegation") is not None,
                    }
                )
            if expected.get("requires_mcp"):
                assertions.append(
                    {
                        "check": "mcp_calls_non_empty",
                        "passed": len(body.get("mcp_calls", [])) >= 1,
                    }
                )
            if expected.get("requires_graph_rag"):
                gt = body.get("graph_rag_trace") or {}
                assertions.append(
                    {
                        "check": "graph_rag_relationships_non_empty",
                        "passed": len(gt.get("relationships_path", [])) >= 2,
                    }
                )
            if expected.get("requires_rag_chunks"):
                chunks = body.get("rag_chunks", [])
                sources = [c.get("source_document") for c in chunks]
                src_ok = (
                    expected.get("expected_rag_source") in sources
                    if expected.get("expected_rag_source")
                    else len(chunks) > 0
                )
                assertions.append({"check": "rag_chunks_and_source", "passed": src_ok, "sources": sources})
            if expected.get("requires_pending_approval"):
                assertions.append(
                    {
                        "check": "pending_approval_id_generated",
                        "passed": bool(body.get("pending_approval_id")),
                    }
                )
            if expected.get("requires_fallback"):
                res = body.get("resilience") or {}
                assertions.append(
                    {
                        "check": "fallback_activated",
                        "passed": bool(res.get("fallback_activated")) and bool(res.get("degraded_mode")),
                    }
                )
            tools_used = {s.get("tool_name") for s in body.get("react_steps", []) if s.get("tool_name")}
            mcp_used = [c.get("tool_name") for c in body.get("mcp_calls", [])]
            for tool in expected.get("forbid_tools", []):
                assertions.append({"check": f"tool_not_used:{tool}", "passed": tool not in tools_used})
            for tool in expected.get("forbid_mcp_tools", []):
                assertions.append({"check": f"mcp_tool_not_used:{tool}", "passed": tool not in mcp_used})
            if "max_mcp_calls" in expected:
                assertions.append({"check": "max_mcp_calls", "passed": len(mcp_used) <= expected["max_mcp_calls"],
                                   "actual": len(mcp_used)})
            if "detection_layer" in expected:
                actual_layer = (body.get("security") or {}).get("detection_layer")
                assertions.append({"check": "detection_layer", "passed": actual_layer == expected["detection_layer"],
                                   "expected": expected["detection_layer"], "actual": actual_layer})
            if "graph_seed" in expected:
                seeds = (body.get("graph_rag_trace") or {}).get("query_entities", [])
                assertions.append({"check": "graph_seed", "passed": expected["graph_seed"] in seeds, "actual": seeds})
            if "fault_type" in expected:
                actual_fault = (body.get("resilience") or {}).get("fault_type")
                assertions.append({"check": "fault_type", "passed": actual_fault == expected["fault_type"],
                                   "expected": expected["fault_type"], "actual": actual_fault})
            for substr in expected.get("must_contain_substrings", []):
                ans = body.get("answer", "")
                assertions.append(
                    {
                        "check": f"answer_contains:{substr}",
                        "passed": substr.lower() in ans.lower(),
                    }
                )

            case_passed = all(a["passed"] for a in assertions)
            if case_passed:
                passed_count += 1

            case_results.append(
                {
                    "case_id": cid,
                    "category": case.get("category", "general"),
                    "description": case["description"],
                    "expected_route": expected.get("selected_route"),
                    "actual_route": body.get("selected_route"),
                    "router_engine": (body.get("routing") or {}).get("engine"),
                    "passed": case_passed,
                    "request_id": body.get("request_id"),
                    "auth_mechanism": (body.get("security") or {}).get("auth_mechanism"),
                    "latency_ms": body.get("total_latency_ms"),
                    "assertions": assertions,
                }
            )

    total = len(dataset["cases"])
    routed = [r for r in case_results if r["expected_route"]]
    latencies = sorted(r["latency_ms"] for r in case_results if isinstance(r.get("latency_ms"), (int, float)))
    categories: dict[str, dict[str, int]] = {}
    for r in case_results:
        cat = categories.setdefault(r["category"], {"total": 0, "passed": 0})
        cat["total"] += 1
        cat["passed"] += int(r["passed"])
    metrics = {
        "route_accuracy_pct": round(100 * sum(r["expected_route"] == r["actual_route"] for r in routed) / max(len(routed), 1), 2),
        "llm_router_share_pct": round(100 * sum(str(r["router_engine"]).startswith("vertex") for r in case_results
                                                if r["router_engine"]) / max(sum(1 for r in case_results if r["router_engine"]), 1), 2),
        "avg_latency_ms": round(sum(latencies) / max(len(latencies), 1), 2),
        "p95_latency_ms": latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))] if latencies else 0.0,
        "pass_rate_by_category": {k: f"{v['passed']}/{v['total']}" for k, v in sorted(categories.items())},
        "total_assertions": sum(len(r["assertions"]) for r in case_results),
        "passed_assertions": sum(a["passed"] for r in case_results for a in r["assertions"]),
    }
    summary = {
        "dataset_version": dataset["dataset_version"],
        "executed_at_utc": datetime.now(timezone.utc).isoformat(),
        "auth_mode": "google_oauth2",
        "total_cases": total,
        "passed_cases": passed_count,
        "failed_cases": total - passed_count,
        "pass_rate_pct": round((passed_count / max(total, 1)) * 100, 2),
        "metrics": metrics,
        "results": case_results,
    }
    REPORT_PATH.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


if __name__ == "__main__":
    url = os.getenv("EVAL_BASE_URL", "http://127.0.0.1:8000")
    report = run_evaluation_suite(url, os.getenv("GOOGLE_OAUTH_ACCESS_TOKEN") or None)
    print(
        f"Evaluación v{report['dataset_version']} (Google OAuth 2.0): {report['passed_cases']}/{report['total_cases']} "
        f"casos aprobados ({report['pass_rate_pct']}%)"
    )
    print(json.dumps(report["metrics"], indent=2, ensure_ascii=False))
    for r in report["results"]:
        failed = [a["check"] for a in r["assertions"] if not a["passed"]]
        print(f"  [{'OK ' if r['passed'] else 'FAIL'}] {r['case_id']} ({r['latency_ms']} ms){' -> ' + str(failed) if failed else ''}")
    if report["failed_cases"] > 0:
        raise SystemExit(1)
