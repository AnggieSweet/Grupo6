"""Main FastAPI Gateway authenticated with Google OAuth 2.0 exposing Principal Agent, HITL Approvals, Sessions, Logs & Metrics."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.agents.orchestrator import OmniOpsOrchestrator
from app.config import Settings, get_settings
from app.knowledge.graph_rag import SupplyChainGraphRAG
from app.knowledge.rag_documental import DocumentRAG
from app.mcp_server.client import OmniOpsMCPClient
from app.memory.store import PersistentStateStore
from app.models import ApprovalRequest, AuthenticatedPrincipal, QueryRequest, QueryResponse
from app.security import verify_api_token

app = FastAPI(
    title="OmniOps Retail Hub - Sistema Multiagente Desplegado (Google OAuth 2.0 + Vertex AI)",
    version="1.0.0",
    description=(
        "Sistema Multiagente en producción autenticado con Google OAuth 2.0 y potenciado por Vertex AI Gemini (ADC/OAuth), "
        "con Router + Worker ReAct, Delegación A2A, Servidor MCP real, GraphRAG, RAG Documental, Memoria SQLite y Control HITL."
    ),
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

_orchestrator_instance: OmniOpsOrchestrator | None = None
_cached_db_path: str | None = None


@app.get("/", include_in_schema=False)
async def chat_frontend() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


def get_orchestrator() -> OmniOpsOrchestrator:
    """Return singleton orchestrator scoped to active configuration."""
    global _orchestrator_instance, _cached_db_path
    settings: Settings = get_settings()
    db_key = (
        f"{settings.sqlite_db_path}|{settings.specialist_a2a_url}|"
        f"{settings.enable_response_cache}|{settings.enable_vertex_llm}"
    )
    if _orchestrator_instance is None or _cached_db_path != db_key:
        store = PersistentStateStore(
            db_path=settings.sqlite_db_path,
            jsonl_log_path=settings.execution_log_path,
        )
        graph_rag = SupplyChainGraphRAG()
        doc_rag = DocumentRAG(docs_dir=settings.docs_dir)
        mcp_client = OmniOpsMCPClient()
        _orchestrator_instance = OmniOpsOrchestrator(
            settings=settings,
            store=store,
            graph_rag=graph_rag,
            doc_rag=doc_rag,
            mcp_client=mcp_client,
        )
        _cached_db_path = db_key
    return _orchestrator_instance


@app.get("/health")
async def healthcheck() -> dict[str, Any]:
    orch = get_orchestrator()
    return {
        "status": "healthy",
        "service": orch.settings.app_name,
        "version": "1.0.0",
        "auth_mode": orch.settings.google_auth_mode,
        "vertex_project": orch.settings.google_cloud_project,
        "vertex_model": orch.settings.gemini_model,
        "graph_nodes": orch.graph_rag.graph.number_of_nodes(),
        "graph_edges": orch.graph_rag.graph.number_of_edges(),
        "rag_chunks_indexed": len(orch.doc_rag.chunks),
        "specialist_a2a_url": orch.settings.specialist_a2a_url,
    }


@app.post("/api/v1/query", response_model=QueryResponse)
async def execute_agent_query(
    payload: QueryRequest,
    principal: AuthenticatedPrincipal = Depends(verify_api_token),
) -> QueryResponse:
    orch = get_orchestrator()
    return await orch.handle_query(payload, principal=principal)


@app.post("/api/v1/approve", response_model=QueryResponse)
async def approve_hitl_action(
    payload: ApprovalRequest,
    principal: AuthenticatedPrincipal = Depends(verify_api_token),
) -> QueryResponse:
    orch = get_orchestrator()
    try:
        return await orch.resume_after_approval(payload, principal=principal)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@app.get("/api/v1/sessions/{session_id}")
async def get_session_state(
    session_id: str,
    _principal: AuthenticatedPrincipal = Depends(verify_api_token),
) -> dict[str, Any]:
    orch = get_orchestrator()
    return orch.store.get_session(session_id)


@app.get("/logs/{request_id}")
async def get_execution_log_by_id(
    request_id: str,
    _principal: AuthenticatedPrincipal = Depends(verify_api_token),
) -> dict[str, Any]:
    orch = get_orchestrator()
    record = orch.store.get_execution_log(request_id)
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No se encontró registro de ejecución para request_id='{request_id}'.",
        )
    return record


@app.get("/logs")
async def list_execution_logs(
    limit: int = Query(default=20, ge=1, le=100),
    _principal: AuthenticatedPrincipal = Depends(verify_api_token),
) -> dict[str, Any]:
    orch = get_orchestrator()
    items = orch.store.list_recent_logs(limit=limit)
    return {"count": len(items), "logs": items}


@app.get("/api/v1/metrics")
async def get_observability_metrics(
    _principal: AuthenticatedPrincipal = Depends(verify_api_token),
) -> dict[str, Any]:
    orch = get_orchestrator()
    return orch.metrics.snapshot()
