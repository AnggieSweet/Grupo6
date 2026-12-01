"""Pydantic schemas for API contracts, Google OAuth identity, ReAct traces, A2A protocol, RAG/GraphRAG, MCP, and logs."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class AuthenticatedPrincipal(BaseModel):
    principal_masked: str
    auth_mechanism: str


class QueryRequest(BaseModel):
    query: str = Field(..., min_length=2, description="Solicitud en lenguaje natural")
    session_id: str = Field(
        default="default-session",
        description="Identificador de hilo para memoria persistente",
    )
    user_role: str = Field(
        default="analyst",
        description="Rol del usuario solicitante (analyst, support_agent, supervisor)",
    )
    simulate_fault: Literal[
        "none", "timeout", "upstream_error", "llm_primary_down", "llm_outage"
    ] = Field(
        default="none",
        description=(
            "Provoca un fallo real y controlado: 'timeout'/'upstream_error' en el especialista A2A; "
            "'llm_primary_down' fuerza un 404 real de Vertex AI en el modelo primario (activa modelo alternativo); "
            "'llm_outage' fuerza la caída de ambos modelos (activa planificador determinista de respaldo)."
        ),
    )
    bypass_cache: bool = Field(
        default=False,
        description="Desactiva caché cuando se desea forzar ejecución completa",
    )


class ApprovalRequest(BaseModel):
    approval_id: str = Field(..., description="ID de solicitud pendiente de aprobación humana")
    session_id: str = Field(..., description="ID de la sesión original a reanudar")
    approved: bool = Field(..., description="True para aprobar acción crítica, False para rechazar")
    reviewer: str = Field(default="supervisor_turno", description="Identificador del aprobador")
    notes: str = Field(default="", description="Comentario de auditoría")


class ReActStep(BaseModel):
    iteration: int
    thought: str
    tool_name: str | None = None
    tool_input: dict[str, Any] = Field(default_factory=dict)
    observation: Any = None
    decision: Literal["CONTINUE", "FINAL_ANSWER", "PAUSE_FOR_HITL", "FALLBACK_EXIT"]
    planner_engine: str = "deterministic_policy"
    latency_ms: float = 0.0


class A2ADelegationTrace(BaseModel):
    specialist_agent: str
    agent_card_url: str
    endpoint: str
    task_id: str
    request_payload: dict[str, Any]
    response_payload: dict[str, Any]
    utilized_in_answer: str
    latency_ms: float


class GraphTraversalTrace(BaseModel):
    query_entities: list[str]
    visited_nodes: list[str]
    relationships_path: list[str]
    reasoning_paths: list[str] = Field(default_factory=list)
    impact_summary: dict[str, Any]


class RAGDocumentChunk(BaseModel):
    chunk_id: str
    source_document: str
    section: str
    score: float
    excerpt: str


class MCPCallTrace(BaseModel):
    server_name: str
    transport: str
    tool_name: str
    arguments: dict[str, Any]
    result: dict[str, Any]
    latency_ms: float


class SecurityEvent(BaseModel):
    authorized: bool
    auth_mechanism: str = "google_oauth2"
    principal_masked: str = "anonymous"
    guardrail_triggered: bool = False
    blocked_reason: str | None = None
    policy_rule: str | None = None
    detection_layer: str | None = None


class ResilienceTrace(BaseModel):
    fault_detected: bool = False
    fault_type: str | None = None
    retries_attempted: int = 0
    fallback_activated: bool = False
    fallback_strategy: str | None = None
    degraded_mode: bool = False
    llm_model_used: str | None = None
    llm_calls: list[dict[str, Any]] = Field(default_factory=list)
    grounding_check: str | None = None


class RoutingDecision(BaseModel):
    route: str
    intent: str
    engine: str
    rationale: str
    order_ids: list[str] = Field(default_factory=list)
    graph_entities: list[str] = Field(default_factory=list)


class QueryResponse(BaseModel):
    request_id: str
    session_id: str
    status: Literal[
        "completed",
        "awaiting_human_approval",
        "blocked_by_security",
        "completed_with_fallback",
    ]
    selected_route: str
    routing: RoutingDecision | None = None
    stop_condition: str
    answer: str
    pending_approval_id: str | None = None
    cache_hit: bool = False
    total_latency_ms: float
    react_steps: list[ReActStep] = Field(default_factory=list)
    a2a_delegation: A2ADelegationTrace | None = None
    graph_rag_trace: GraphTraversalTrace | None = None
    rag_chunks: list[RAGDocumentChunk] = Field(default_factory=list)
    mcp_calls: list[MCPCallTrace] = Field(default_factory=list)
    security: SecurityEvent
    resilience: ResilienceTrace
    memory_context_used: dict[str, Any] = Field(default_factory=dict)


class A2ATaskRequest(BaseModel):
    jsonrpc: str = "2.0"
    id: str
    method: Literal["tasks/send"] = "tasks/send"
    params: dict[str, Any]
