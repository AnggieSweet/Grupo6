"""Specialist Agent exposed via Agent-to-Agent (A2A) protocol (/.well-known/agent.json + JSON-RPC /a2a/tasks)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, HTTPException

from app.config import get_settings
from app.models import A2ATaskRequest

specialist_app = FastAPI(
    title="OmniOps SLA & Logistics Risk Specialist (A2A Agent)",
    version="1.0.0",
    description="Agente especialista A2A para cálculo de penalizaciones SLA, costo-beneficio de re-ruteo inter-CD y compensaciones B2B/B2C.",
)


@specialist_app.get("/health")
async def specialist_health() -> dict[str, str]:
    return {"status": "healthy", "agent": "OmniOps-SLA-Risk-Specialist", "protocol": "A2A-1.0"}


@specialist_app.get("/.well-known/agent.json")
async def get_agent_card() -> dict[str, Any]:
    """Standard A2A Agent Discovery Card."""
    settings = get_settings()
    return {
        "name": "OmniOps-SLA-Risk-Specialist",
        "description": "Especialista cuantitativo en riesgo logístico, penalizaciones contractuales SLA y optimización de re-despacho entre centros de distribución.",
        "url": f"{settings.specialist_a2a_url}/a2a/tasks",
        "version": "1.0.0",
        "protocolVersion": "A2A-JSONRPC-2.0",
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": True,
        },
        "skills": [
            {
                "id": "evaluate_sla_and_reroute",
                "name": "Evaluación Financiera de SLA y Re-ruteo Óptimo",
                "description": "Calcula multa contractual SLA, evalúa stock en bodegas de respaldo y recomienda plan óptimo de mitigación.",
                "tags": ["sla", "logistics", "rerouting", "compensation"],
            }
        ],
    }


@specialist_app.post("/a2a/tasks")
async def handle_a2a_task(req: A2ATaskRequest) -> dict[str, Any]:
    """Process an incoming A2A JSON-RPC 2.0 task/send request from the Principal Orchestrator."""
    params = req.params or {}
    task_id = params.get("task_id", req.id)
    payload = params.get("input", {})
    simulate_fault = payload.get("simulate_fault", "none")

    # Real fault provocation hooks for Resilience verification
    if simulate_fault == "timeout":
        await asyncio.sleep(4.0)
    elif simulate_fault == "upstream_error":
        raise HTTPException(
            status_code=503,
            detail="A2A Specialist Engine temporarily unavailable (Upstream Compute Fault).",
        )

    order = payload.get("order_data", {})
    inventory = payload.get("inventory_data", {})
    graph_impact = payload.get("graph_impact", {})

    # Never invent figures: every quantitative input must come from the verified MCP observation.
    required = ("total_usd", "delay_hours", "tier", "quantity", "assigned_cd")
    missing = [k for k in required if order.get(k) is None]
    if missing or not order.get("found", True) or not inventory.get("warehouses"):
        return {
            "jsonrpc": "2.0",
            "id": req.id,
            "error": {
                "code": -32602,
                "message": "Encargo A2A incompleto: faltan datos verificados de orden/inventario.",
                "data": {"missing_fields": missing, "inventory_present": bool(inventory.get("warehouses"))},
            },
        }

    total_usd = float(order["total_usd"])
    delay_hours = int(order["delay_hours"])
    tier = str(order["tier"])
    quantity = int(order["quantity"])
    assigned_cd = str(order["assigned_cd"])

    is_enterprise = "B2B" in tier.upper()
    if is_enterprise and delay_hours > 24:
        sla_penalty_rate = 0.08
        sla_penalty_usd = round(total_usd * sla_penalty_rate, 2)
        sla_breached = True
    elif (not is_enterprise) and delay_hours > 48:
        sla_penalty_rate = 0.05
        sla_penalty_usd = min(round(total_usd * sla_penalty_rate, 2), 100.0)
        sla_breached = True
    else:
        sla_penalty_rate = 0.0
        sla_penalty_usd = 0.0
        sla_breached = False

    # Identify best alternative warehouse with sufficient stock
    warehouses = inventory.get("warehouses", {})
    optimal_cd = None
    available_units = 0
    for cd_name, stock_info in warehouses.items():
        if cd_name != assigned_cd and int(stock_info.get("available", 0)) >= quantity:
            optimal_cd = cd_name
            available_units = int(stock_info.get("available", 0))
            break

    if not optimal_cd and graph_impact.get("backup_warehouses"):
        optimal_cd = str(graph_impact["backup_warehouses"][0]).split(" ")[0]

    express_transfer_cost_usd = round(45.0 * max(quantity, 1), 2) if optimal_cd else 0.0
    cancellation_exposure_usd = total_usd
    net_protected_revenue_usd = round(
        cancellation_exposure_usd - express_transfer_cost_usd - sla_penalty_usd, 2
    )

    recommendation = (
        f"Re-despachar inmediatamente {quantity} unidad(es) desde {optimal_cd} vía transporte prioritario "
        f"AIR_24H (costo logístico USD {express_transfer_cost_usd:.2f}) y acreditar bonificación contractual SLA "
        f"del {int(sla_penalty_rate * 100)}% (USD {sla_penalty_usd:.2f}), protegiendo USD {net_protected_revenue_usd:.2f} de ingreso neto."
        if optimal_cd
        else f"Sin stock alterno inmediato; activar nota de crédito SLA por USD {sla_penalty_usd:.2f} y escalar a compras."
    )

    return {
        "jsonrpc": "2.0",
        "id": req.id,
        "result": {
            "task_id": task_id,
            "status": "completed",
            "specialist_agent": "OmniOps-SLA-Risk-Specialist",
            "processed_at_utc": datetime.now(timezone.utc).isoformat(),
            "artifacts": {
                "sla_breached": sla_breached,
                "sla_penalty_rate": sla_penalty_rate,
                "sla_penalty_usd": sla_penalty_usd,
                "optimal_backup_warehouse": optimal_cd,
                "backup_available_units": available_units,
                "express_reroute_cost_usd": express_transfer_cost_usd,
                "net_protected_revenue_usd": net_protected_revenue_usd,
                "specialist_recommendation": recommendation,
            },
        },
    }
