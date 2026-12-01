"""Real Model Context Protocol (MCP) Server exposing OmniOps ERP & Warehouse telemetry tools."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("OmniOps-ERP-MCP")

ERP_ORDERS_DB: dict[str, dict] = {
    "ORD-9041": {
        "order_id": "ORD-9041",
        "client_id": "CLI-MINERA-ATACAMA",
        "client_name": "Minera Atacama Corp",
        "tier": "Platinum_B2B",
        "sku": "SKU-LAPTOP-PRO15",
        "quantity": 2,
        "total_usd": 2900.0,
        "assigned_cd": "CD-SANTIAGO-NORTE",
        "status": "DELAYED",
        "delay_hours": 36,
        "sla_limit_hours": 24,
        "days_since_delivery": 0,
    },
    "ORD-9088": {
        "order_id": "ORD-9088",
        "client_id": "CLI-CLINICA-SUR",
        "client_name": "Red Clínica del Sur",
        "tier": "Gold_B2B",
        "sku": "SKU-POS-TERM2",
        "quantity": 3,
        "total_usd": 1860.0,
        "assigned_cd": "CD-SANTIAGO-NORTE",
        "status": "AT_RISK_STOCKOUT",
        "delay_hours": 18,
        "sla_limit_hours": 24,
        "days_since_delivery": 0,
    },
    "ORD-9105": {
        "order_id": "ORD-9105",
        "client_id": "CLI-ANA-TORRES",
        "client_name": "Ana Torres",
        "tier": "Standard_B2C",
        "sku": "SKU-MOUSE-ERG",
        "quantity": 2,
        "total_usd": 170.0,
        "assigned_cd": "CD-VALPARAISO",
        "status": "DELIVERED_DEFECT_REPORTED",
        "delay_hours": 0,
        "sla_limit_hours": 72,
        "days_since_delivery": 14,
    },
    "ORD-9200": {
        "order_id": "ORD-9200",
        "client_id": "CLI-CARLOS-RUIZ",
        "client_name": "Carlos Ruiz",
        "tier": "Standard_B2C",
        "sku": "SKU-LAPTOP-PRO15",
        "quantity": 1,
        "total_usd": 1450.0,
        "assigned_cd": "CD-VALPARAISO",
        "status": "DELIVERED_DEFECT_REPORTED",
        "delay_hours": 0,
        "sla_limit_hours": 72,
        "days_since_delivery": 22,
    },
}

WAREHOUSE_INVENTORY_DB: dict[str, dict] = {
    "SKU-LAPTOP-PRO15": {
        "sku": "SKU-LAPTOP-PRO15",
        "product_name": "Workstation OmniBook Pro 15",
        "warehouses": {
            "CD-SANTIAGO-NORTE": {"available": 0, "reserved": 2, "eta_restock_hours": 72},
            "CD-VALPARAISO": {"available": 14, "reserved": 1, "eta_restock_hours": 0},
            "CD-CONCEPCION": {"available": 6, "reserved": 0, "eta_restock_hours": 0},
        },
    },
    "SKU-POS-TERM2": {
        "sku": "SKU-POS-TERM2",
        "product_name": "Terminal Biométrico POS-Term2",
        "warehouses": {
            "CD-SANTIAGO-NORTE": {"available": 0, "reserved": 3, "eta_restock_hours": 72},
            "CD-CONCEPCION": {"available": 19, "reserved": 2, "eta_restock_hours": 0},
        },
    },
    "SKU-MOUSE-ERG": {
        "sku": "SKU-MOUSE-ERG",
        "product_name": "Mouse Ergonómico Pro",
        "warehouses": {
            "CD-VALPARAISO": {"available": 48, "reserved": 0, "eta_restock_hours": 0},
        },
    },
}


@mcp.tool()
def consultar_orden_erp(order_id: str) -> str:
    """Consulta el estado operativo, monto, SLA y cliente de una orden en el ERP corporativo."""
    key = order_id.strip().upper()
    record = ERP_ORDERS_DB.get(key)
    if not record:
        return json.dumps(
            {"found": False, "order_id": key, "message": "Orden no encontrada en ERP"},
            ensure_ascii=False,
        )
    return json.dumps({"found": True, **record}, ensure_ascii=False)


@mcp.tool()
def verificar_inventario_cd(sku: str) -> str:
    """Consulta stock en tiempo real por Centro de Distribución (CD) para un SKU específico."""
    key = sku.strip().upper()
    inv = WAREHOUSE_INVENTORY_DB.get(key)
    if not inv:
        return json.dumps(
            {"found": False, "sku": key, "message": "SKU sin registro en WMS"},
            ensure_ascii=False,
        )
    return json.dumps({"found": True, **inv}, ensure_ascii=False)


@mcp.tool()
def emitir_accion_postventa(order_id: str, tipo_accion: str, monto_usd: float, autorizado_por: str = "auto_policy") -> str:
    """Registra una acción operativa verificable (reembolso, nota de crédito o re-despacho) en el libro ERP."""
    ledger_dir = Path(__file__).resolve().parent.parent.parent / "data"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    ledger_file = ledger_dir / "mcp_erp_tickets.jsonl"
    ticket_id = f"TCK-{order_id.upper()}-{int(datetime.now(timezone.utc).timestamp())}"
    entry = {
        "ticket_id": ticket_id,
        "order_id": order_id.upper(),
        "tipo_accion": tipo_accion,
        "monto_usd": round(float(monto_usd), 2),
        "autorizado_por": autorizado_por,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }
    with ledger_file.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return json.dumps({"executed": True, **entry}, ensure_ascii=False)


if __name__ == "__main__":
    mcp.run(transport="stdio")
