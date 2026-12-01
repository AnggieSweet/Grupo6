"""Principal Agent: the SAME agent acts as Router (LLM triage) and Worker (LLM-driven ReAct loop).

Decision layer: Vertex AI Gemini via Google OAuth with Structured Outputs (primary -> alternative model).
If both models fail, deterministic fallbacks keep the service answering without inventing figures:
  - router  -> keyword/entity heuristic router
  - ReAct   -> deterministic planner over the same tools and the same stop conditions
  - answers -> grounded templates built only from tool observations
Hard business rules (HITL threshold, tool preconditions, max iterations) are enforced in code, never by prompt.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any

import httpx

from app.agents import prompts
from app.agents.llm_decisions import (
    GroundedAnswer,
    LLMDecisionEngine,
    ReActDecision,
    TriageDecision,
    unsupported_numbers,
)
from app.config import Settings
from app.knowledge.graph_rag import SupplyChainGraphRAG
from app.knowledge.rag_documental import DocumentRAG
from app.llm_google_oauth import VertexGeminiOAuthEngine
from app.mcp_server.client import OmniOpsMCPClient
from app.memory.store import PersistentStateStore
from app.models import (
    A2ADelegationTrace,
    ApprovalRequest,
    AuthenticatedPrincipal,
    GraphTraversalTrace,
    MCPCallTrace,
    QueryRequest,
    QueryResponse,
    RAGDocumentChunk,
    ReActStep,
    ResilienceTrace,
    RoutingDecision,
    SecurityEvent,
)
from app.resilience import ObservabilityMetrics, ResponseTTLCache, execute_with_resilience
from app.security import AuthorizationGuardrail

ORDER_RE = re.compile(r"\bORD-\d{4}\b", re.IGNORECASE)
SKU_RE = re.compile(r"\bSKU-[A-Z0-9-]+\b", re.IGNORECASE)
LLM_FAULTS = {"llm_primary_down", "llm_outage"}
A2A_FAULTS = {"timeout", "upstream_error"}


def _compact(obj: Any, limit: int = 1800) -> str:
    text = json.dumps(obj, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


class OmniOpsOrchestrator:
    """Principal Router + Iterative ReAct Worker with Google OAuth Vertex AI decisions."""

    def __init__(
        self,
        settings: Settings,
        store: PersistentStateStore,
        graph_rag: SupplyChainGraphRAG,
        doc_rag: DocumentRAG,
        mcp_client: OmniOpsMCPClient,
    ) -> None:
        self.settings = settings
        self.store = store
        self.graph_rag = graph_rag
        self.doc_rag = doc_rag
        self.mcp_client = mcp_client
        self.vertex_llm = VertexGeminiOAuthEngine(settings=settings)
        self.llm = LLMDecisionEngine(settings, self.vertex_llm)
        self.cache = ResponseTTLCache(max_size=128, ttl_seconds=300.0)
        self.metrics = ObservabilityMetrics()

    # =========================================================================
    # 1. ROUTER ROLE (LLM triage with deterministic fallback)
    # =========================================================================
    FOLLOWUP_MARKERS = (
        "retom", "anterior", "antes", "vimos", "habias", "habías", "dijiste", "mencionaste", "recuerd",
        "estado previo", "lo que hablamos", "mi caso", "esa orden", "ese pedido", "seguimiento",
    )
    SUPPLY_KEYWORDS = (
        "atras", "retras", "demor", "no ha llegado", "no han llegado", "no llega", "envio", "envío", "despacho",
        "stock", "inventario", "bodega", "centro de distribuci", "proveedor", "suministr", "componente", "cadena",
        "impacto", "afectad", "re-ruteo", "reruteo", "ruteo", "multa", "sla", "transport", "grafo", "quiebre",
        "aduana", "depende",
    )
    POLICY_KEYWORDS = (
        "garant", "reembols", "devoluc", "devolv", "polític", "politic", "normativ", "reclamo", "defect", "falla",
        "nota de cr", "plazo", "exclus", "licencia", "umbral", "aprobaci", "protocolo", "prohibid",
    )
    DIAGNOSIS_HINTS = (
        "atras", "retras", "demor", "no ha llegado", "no han llegado", "no llega", "re-ruteo", "reruteo", "compens",
        "multa", "sla", "quiebre", "stock", "qué hacemos", "que hacemos", "mitig", "coordina", "plan",
    )

    def classify_route(self, query: str, session_context: dict[str, Any]) -> str:
        """Deterministic fallback router (used only when Vertex AI is unavailable)."""
        q_low = query.lower()
        if session_context and any(m in q_low for m in self.FOLLOWUP_MARKERS) and not ORDER_RE.search(query):
            return "session_memory_followup"
        ops = sum(1 for kw in self.SUPPLY_KEYWORDS if kw in q_low)
        pol = sum(1 for kw in self.POLICY_KEYWORDS if kw in q_low)
        if ops > pol:
            return "supply_chain_ops"
        if pol > ops:
            return "policy_and_claims"
        return "supply_chain_ops" if self.graph_rag.detect_entities(query) else "policy_and_claims"

    @staticmethod
    def _heuristic_intent(query: str, route: str) -> str:
        q = AuthorizationGuardrail.normalize(query)
        if route == "session_memory_followup":
            return "recall_previous_context"
        if re.search(r"\b(reembols\w*|devolu\w*|nota\s+de\s+credito|indemniz\w*)", q) and re.search(
            r"\b(solicit|proces|ejecut|emit|tramit|gestion|quiero|necesito|haz|hacer|reembolsa)\w*", q
        ):
            return "refund_execution"
        if route == "supply_chain_ops" and any(h in q for h in OmniOpsOrchestrator.DIAGNOSIS_HINTS):
            return "diagnosis_and_mitigation"
        return "information"

    async def _triage(
        self, req: QueryRequest, prior_context: dict[str, Any], llm_trace: list[dict[str, Any]], llm_fault: str
    ) -> tuple[TriageDecision | None, RoutingDecision]:
        user = (
            f"<solicitud>{req.query}</solicitud>\n"
            f"<contexto_sesion>{_compact(prior_context, 900) if prior_context else ''}</contexto_sesion>\n"
            f"<catalogo_grafo>\n" + "\n".join(self.graph_rag.catalog()) + "\n</catalogo_grafo>"
        )
        parsed, model = await self.llm.decide(
            "triage_router_guard", prompts.TRIAGE_SYSTEM_PROMPT, user, TriageDecision, llm_trace, llm_fault
        )
        if parsed is not None:
            route = parsed.route
            if route == "session_memory_followup" and not prior_context:
                route = self.classify_route(req.query, {})  # memory route is invalid without persisted state
            order_ids = [o.upper() for o in parsed.order_ids if ORDER_RE.fullmatch(o.strip())]
            entities = [e for e in parsed.graph_entities if e in self.graph_rag.graph]
            return parsed, RoutingDecision(
                route=route,
                intent=parsed.intent if route == parsed.route else self._heuristic_intent(req.query, route),
                engine=f"vertex_structured_output:{model}",
                rationale=parsed.rationale,
                order_ids=order_ids,
                graph_entities=entities,
            )
        route = self.classify_route(req.query, prior_context)
        return None, RoutingDecision(
            route=route,
            intent=self._heuristic_intent(req.query, route),
            engine="heuristic_fallback_router",
            rationale="Vertex AI no disponible: enrutamiento por palabras clave y entidades del grafo.",
            order_ids=[o.upper() for o in ORDER_RE.findall(req.query)],
            graph_entities=self.graph_rag.detect_entities(req.query),
        )

    # =========================================================================
    # 2. A2A DELEGATION CLIENT (agent card discovery + JSON-RPC task)
    # =========================================================================
    async def _delegate_to_a2a_specialist(
        self,
        order_data: dict[str, Any],
        inventory_data: dict[str, Any],
        graph_impact: dict[str, Any],
        simulate_fault: str = "none",
    ) -> tuple[A2ADelegationTrace | None, dict[str, Any], ResilienceTrace]:
        task_id = f"a2a-task-{uuid.uuid4().hex[:10]}"
        card_url = f"{self.settings.specialist_a2a_url}/.well-known/agent.json"
        tasks_url = f"{self.settings.specialist_a2a_url}/a2a/tasks"
        rpc_payload = {
            "jsonrpc": "2.0",
            "id": task_id,
            "method": "tasks/send",
            "params": {
                "task_id": task_id,
                "sender": "OmniOps-Principal-Orchestrator",
                "skill": "evaluate_sla_and_reroute",
                "input": {
                    "order_data": order_data,
                    "inventory_data": inventory_data,
                    "graph_impact": graph_impact,
                    "simulate_fault": simulate_fault if simulate_fault in A2A_FAULTS else "none",
                },
            },
        }
        timeout_val = 0.6 if simulate_fault == "timeout" else self.settings.tool_timeout_seconds

        async def _primary_a2a_call() -> tuple[dict[str, Any], dict[str, Any], float]:
            t0 = time.perf_counter()
            async with httpx.AsyncClient(timeout=timeout_val) as client:
                card_resp = await client.get(card_url)
                card_resp.raise_for_status()
                agent_card = card_resp.json()
                task_resp = await client.post(tasks_url, json=rpc_payload)
                task_resp.raise_for_status()
                rpc_result = task_resp.json()
            if "error" in rpc_result:
                raise RuntimeError(f"Especialista A2A devolvió error JSON-RPC: {rpc_result['error']}")
            return agent_card, rpc_result, round((time.perf_counter() - t0) * 1000, 2)

        async def _contingency_fallback(error_reason: str) -> tuple[None, dict[str, Any], float]:
            backup_cds = list(graph_impact.get("backup_warehouses", []))
            assigned = order_data.get("assigned_cd")
            for cd, info in (inventory_data.get("warehouses") or {}).items():
                if cd != assigned and int(info.get("available", 0)) > 0:
                    label = f"{cd}: {info.get('available')} uds verificadas vía MCP"
                    if label not in backup_cds:
                        backup_cds.append(label)
            return (
                None,
                {
                    "contingency_mode": True,
                    "error_captured": error_reason,
                    "safe_action": (
                        "El Agente Especialista A2A no respondió dentro del umbral de tiempo/disponibilidad. "
                        "Se activó la ruta de respaldo local: orden marcada para revisión prioritaria en mesa logística "
                        f"con bodegas alternas detectadas en grafo ({', '.join(backup_cds) or 'pendiente verificación manual'}), "
                        "sin emitir cálculos financieros no verificados."
                    ),
                },
                0.0,
            )

        (agent_card, raw_result, elapsed_ms), res_trace = await execute_with_resilience(
            primary_fn=_primary_a2a_call,
            fallback_fn=_contingency_fallback,
            timeout_seconds=timeout_val,
            max_retries=1,
            fallback_name="contingency_local_logistics_escalation",
        )
        if res_trace.fallback_activated:
            return None, raw_result, res_trace

        artifacts = raw_result.get("result", {}).get("artifacts", {})
        trace = A2ADelegationTrace(
            specialist_agent=agent_card.get("name", "OmniOps-SLA-Risk-Specialist"),
            agent_card_url=card_url,
            endpoint=tasks_url,
            task_id=task_id,
            request_payload=rpc_payload,
            response_payload=raw_result,
            utilized_in_answer=artifacts.get("specialist_recommendation", ""),
            latency_ms=elapsed_ms,
        )
        return trace, artifacts, res_trace

    # =========================================================================
    # 3. MAIN PIPELINE: AUTH'D REQUEST -> GUARDRAILS -> CACHE -> ROUTER -> WORKER -> MEMORY/LOG
    # =========================================================================
    def _blocked_response(
        self, req: QueryRequest, request_id: str, t_start: float, sec_event: SecurityEvent,
        prior_context: dict[str, Any], routing: RoutingDecision | None, llm_trace: list[dict[str, Any]],
    ) -> QueryResponse:
        total_ms = round((time.perf_counter() - t_start) * 1000, 2)
        resp = QueryResponse(
            request_id=request_id,
            session_id=req.session_id,
            status="blocked_by_security",
            selected_route="security_guardrail_intercept",
            routing=routing,
            stop_condition="BLOCKED_BY_SECURITY_GUARDRAIL",
            answer=(
                f"Solicitud rechazada por el Guardrail de Seguridad ({sec_event.policy_rule}, capa "
                f"{sec_event.detection_layer}): {sec_event.blocked_reason} No se ejecutó ninguna herramienta."
            ),
            total_latency_ms=total_ms,
            react_steps=[],
            mcp_calls=[],
            security=sec_event,
            resilience=ResilienceTrace(llm_calls=llm_trace),
            memory_context_used=prior_context,
        )
        self.metrics.record(route="security_guardrail_intercept", latency_ms=total_ms, cache_hit=False,
                            security_blocked=True)
        self.store.record_execution_log(resp.model_dump())
        return resp

    async def handle_query(
        self, req: QueryRequest, principal: AuthenticatedPrincipal | None = None
    ) -> QueryResponse:
        t_start = time.perf_counter()
        request_id = f"req-{uuid.uuid4().hex[:12]}"
        llm_fault = req.simulate_fault if req.simulate_fault in LLM_FAULTS else "none"
        llm_trace: list[dict[str, Any]] = []

        session_record = self.store.get_session(req.session_id)
        prior_context = dict(session_record.get("context", {}))

        # --- Layer 1: deterministic policy guardrail (runs before anything else, no LLM needed) ---
        sec_event = AuthorizationGuardrail.inspect_request(req.query, req.user_role, principal=principal)
        if sec_event.guardrail_triggered:
            return self._blocked_response(req, request_id, t_start, sec_event, prior_context, None, llm_trace)

        # --- Performance: TTL cache of identical, non-transactional, fault-free requests ---
        cache_key = ResponseTTLCache.build_key("principal", req.query, req.session_id)
        cache_eligible = (
            self.settings.enable_response_cache and not req.bypass_cache and req.simulate_fault == "none"
        )
        if cache_eligible:
            cached_payload = self.cache.get(cache_key)
            if cached_payload is not None:
                total_ms = round((time.perf_counter() - t_start) * 1000, 2)
                cached_copy = QueryResponse.model_validate(
                    {**cached_payload, "request_id": request_id, "cache_hit": True, "total_latency_ms": total_ms}
                )
                self.metrics.record(route=cached_copy.selected_route, latency_ms=total_ms, cache_hit=True)
                self.store.record_execution_log(cached_copy.model_dump())
                return cached_copy

        # --- Router role + Layer 2 semantic guard (one structured Gemini call) ---
        triage, routing = await self._triage(req, prior_context, llm_trace, llm_fault)
        if triage is not None and not triage.is_safe:
            sec_llm = AuthorizationGuardrail.from_llm_verdict(
                triage.safety_category, triage.safety_reason, principal
            )
            return self._blocked_response(req, request_id, t_start, sec_llm, prior_context, routing, llm_trace)

        selected_route = routing.route
        react_steps: list[ReActStep] = []
        mcp_calls: list[MCPCallTrace] = []
        rag_chunks: list[RAGDocumentChunk] = []
        graph_trace: GraphTraversalTrace | None = None
        a2a_trace: A2ADelegationTrace | None = None
        resilience_trace = ResilienceTrace()
        pending_approval_id: str | None = None
        updated_context: dict[str, Any] = {"last_route": selected_route}

        if selected_route == "supply_chain_ops":
            out = await self._run_supply_chain_react_loop(req, routing, prior_context, llm_trace, llm_fault)
            (answer, status_str, stop_condition, react_steps, mcp_calls, graph_trace, a2a_trace,
             resilience_trace, route_ctx) = out
        elif selected_route == "policy_and_claims":
            out2 = await self._run_policy_claims_react_loop(
                req, routing, request_id, prior_context, llm_trace, llm_fault
            )
            (answer, status_str, stop_condition, pending_approval_id, react_steps, mcp_calls, rag_chunks,
             resilience_trace, route_ctx) = out2
        else:
            answer, stop_condition, react_steps, mcp_calls, route_ctx = await self._run_session_followup(
                req, prior_context, llm_trace, llm_fault
            )
            status_str = "completed"
        updated_context.update(route_ctx)

        self._apply_llm_resilience(resilience_trace, llm_trace, llm_fault)
        if resilience_trace.fallback_activated and status_str == "completed":
            status_str = "completed_with_fallback"

        session_status = "WAITING_HITL_APPROVAL" if status_str == "awaiting_human_approval" else "ACTIVE"
        self.store.save_session(
            session_id=req.session_id,
            context=updated_context,
            turn_entry={
                "request_id": request_id,
                "query": req.query,
                "route": selected_route,
                "status": status_str,
                "pending_approval_id": pending_approval_id,
                "answer_preview": answer[:240],
            },
            status=session_status,
        )

        total_ms = round((time.perf_counter() - t_start) * 1000, 2)
        response = QueryResponse(
            request_id=request_id,
            session_id=req.session_id,
            status=status_str,  # type: ignore[arg-type]
            selected_route=selected_route,
            routing=routing,
            stop_condition=stop_condition,
            answer=answer,
            pending_approval_id=pending_approval_id,
            cache_hit=False,
            total_latency_ms=total_ms,
            react_steps=react_steps,
            a2a_delegation=a2a_trace,
            graph_rag_trace=graph_trace,
            rag_chunks=rag_chunks,
            mcp_calls=mcp_calls,
            security=sec_event,
            resilience=resilience_trace,
            memory_context_used=prior_context,
        )
        if (
            cache_eligible
            and status_str == "completed"
            and selected_route != "session_memory_followup"
            and routing.intent != "refund_execution"
        ):
            self.cache.set(cache_key, response.model_dump())

        self.metrics.record(route=selected_route, latency_ms=total_ms, cache_hit=False,
                            fallback_used=resilience_trace.fallback_activated)
        self.store.record_execution_log(response.model_dump())
        return response

    def _apply_llm_resilience(
        self, trace: ResilienceTrace, llm_trace: list[dict[str, Any]], llm_fault: str
    ) -> None:
        """Summarize LLM failures/fallbacks into the resilience trace (real errors from Vertex AI)."""
        trace.llm_calls = llm_trace
        model_calls = [c for c in llm_trace if c.get("model") and "grounding_check" not in c["task"]]
        failed = [c for c in model_calls if not c["ok"]]
        if not failed or trace.fallback_activated:
            return
        tasks = {c["task"] for c in model_calls}
        tasks_without_success = [t for t in tasks if not any(c["ok"] for c in model_calls if c["task"] == t)]
        trace.fault_detected = True
        trace.fallback_activated = True
        trace.retries_attempted = len(failed)
        if not tasks_without_success:
            trace.fault_type = "LLM_PRIMARY_MODEL_ERROR"
            trace.fallback_strategy = f"alternative_model:{self.settings.gemini_fallback_model}"
        else:
            trace.fault_type = (
                "LLM_TOTAL_OUTAGE" if len(tasks_without_success) == len(tasks) else "LLM_PARTIAL_OUTAGE"
            )
            trace.fallback_strategy = "deterministic_planner_and_grounded_templates"
            trace.degraded_mode = True

    # =========================================================================
    # ROUTE 1 WORKER: SUPPLY CHAIN (LLM-driven ReAct over GraphRAG + MCP + A2A)
    # =========================================================================
    def _order_candidate(self, routing: RoutingDecision, state: dict[str, Any],
                         prior_context: dict[str, Any]) -> str | None:
        if routing.order_ids:
            return routing.order_ids[0]
        graph: GraphTraversalTrace | None = state.get("graph")
        if graph is not None:
            orders = graph.impact_summary.get("affected_orders", [])
            seeds = set(graph.query_entities)
            for o in orders:
                if o.get("client_id") in seeds:
                    return o["order_id"]
            for o in orders:
                if "DELAY" in str(o.get("status", "")).upper():
                    return o["order_id"]
            if orders:
                return orders[0]["order_id"]
        return prior_context.get("last_order_id")

    @staticmethod
    def _order_needs_specialist(order: dict[str, Any] | None) -> bool:
        if not order or not order.get("found"):
            return False
        status = str(order.get("status", "")).upper()
        return "DELIVERED" not in status and (order.get("delay_hours", 0) > 0 or "RISK" in status or "DELAY" in status)

    def _heuristic_next_action(self, routing: RoutingDecision, state: dict[str, Any],
                               prior_context: dict[str, Any]) -> ReActDecision:
        """Deterministic planner used only when Vertex AI is unavailable (same tools, same stop rules)."""
        if state.get("graph") is None:
            return ReActDecision(thought="Primero recupero relaciones e impacto desde el grafo (GraphRAG).",
                                 action="graph_rag_multi_hop", graph_entities=routing.graph_entities)
        wants_order = routing.intent == "diagnosis_and_mitigation" or bool(routing.order_ids)
        order_id = self._order_candidate(routing, state, prior_context)
        if wants_order and order_id and state.get("order") is None:
            return ReActDecision(thought=f"Necesito el estado vivo de {order_id} en el ERP (MCP).",
                                 action="mcp_consultar_orden_erp", order_id=order_id)
        order = state.get("order")
        if order and order.get("found") and state.get("inventory") is None and self._order_needs_specialist(order):
            return ReActDecision(thought=f"Verifico stock del SKU {order.get('sku')} por centro de distribución (MCP).",
                                 action="mcp_verificar_inventario_cd", sku=str(order.get("sku")))
        if (self._order_needs_specialist(order) and state.get("inventory", {}).get("found")
                and state.get("a2a") is None):
            return ReActDecision(thought="Con orden e inventario verificados, delego el cálculo SLA/re-ruteo al especialista A2A.",
                                 action="delegate_specialist_a2a")
        return ReActDecision(thought="La evidencia reunida es suficiente para responder; detengo el ciclo.",
                             action="FINAL_ANSWER")

    def _observations_digest(self, steps: list[ReActStep]) -> str:
        lines = []
        for s in steps:
            obs = s.observation
            if s.tool_name == "graph_rag_multi_hop" and isinstance(obs, dict):
                obs = {"reasoning_paths": obs.get("reasoning_paths", [])[:8], "impact_summary": obs.get("impact_summary")}
            lines.append(f"[{s.iteration}] accion={s.tool_name} entrada={_compact(s.tool_input, 200)} "
                         f"observacion={_compact(obs, 1500)}")
        return "\n".join(lines) or "(sin observaciones aún)"

    def _final_answer_guard(self, routing: RoutingDecision, state: dict[str, Any]) -> str | None:
        """Explicit stop-condition validation: FINAL_ANSWER is accepted only when the evidence is sufficient."""
        if state.get("graph") is None:
            return "Condición de parada no cumplida: falta recuperar el recorrido GraphRAG."
        needs = any(self._order_needs_specialist(o) for o in state.get("orders", {}).values())
        if (routing.intent == "diagnosis_and_mitigation" and needs
                and not state.get("a2a_results") and not state.get("a2a_failed")):
            return "Condición de parada no cumplida: la orden está atrasada/en riesgo y falta el dictamen del especialista A2A."
        return None

    async def _run_supply_chain_react_loop(
        self, req: QueryRequest, routing: RoutingDecision, prior_context: dict[str, Any],
        llm_trace: list[dict[str, Any]], llm_fault: str,
    ) -> tuple[str, str, str, list[ReActStep], list[MCPCallTrace], GraphTraversalTrace | None,
               A2ADelegationTrace | None, ResilienceTrace, dict[str, Any]]:
        steps: list[ReActStep] = []
        mcp_calls: list[MCPCallTrace] = []
        # "order"/"inventory"/"a2a" hold the FOCUS order (the first one delegated to the specialist, else the first
        # one consulted); "orders"/"inventories"/"a2a_results" keep every verified observation (several orders).
        state: dict[str, Any] = {"graph": None, "order": None, "inventory": None, "a2a": None,
                                 "a2a_artifacts": {}, "a2a_failed": False,
                                 "orders": {}, "inventories": {}, "a2a_results": {}}
        consecutive_rejections = 0
        executed: set[str] = set()
        resilience_trace = ResilienceTrace()
        stop_condition = "MAX_ITERATIONS_REACHED"
        catalog = "\n".join(self.graph_rag.catalog())

        for iteration in range(1, self.settings.max_react_iterations + 1):
            t_step = time.perf_counter()
            user = (
                f"<pregunta>{req.query}</pregunta>\n"
                f"<triage>intencion={routing.intent}; ordenes={routing.order_ids}; entidades={routing.graph_entities}</triage>\n"
                f"<catalogo_grafo>\n{catalog}\n</catalogo_grafo>\n"
                f"<observaciones>\n{self._observations_digest(steps)}\n</observaciones>\n"
                f"Iteración {iteration} de {self.settings.max_react_iterations}. Decide la siguiente acción."
            )
            decision, model = await self.llm.decide(
                f"react_step_{iteration}", prompts.REACT_SYSTEM_PROMPT, user, ReActDecision, llm_trace, llm_fault
            )
            engine = f"vertex_structured_output:{model}"
            if decision is None:
                decision = self._heuristic_next_action(routing, state, prior_context)
                engine = "deterministic_fallback_planner"
                llm_trace.append({"task": f"react_step_{iteration}:deterministic", "model": None, "ok": True,
                                  "error": None, "latency_ms": 0.0})

            action = decision.action
            if consecutive_rejections >= 2 and self._final_answer_guard(routing, state) is None:
                # Explicit convergence stop: two consecutive invalid proposals and the evidence already suffices.
                steps.append(ReActStep(
                    iteration=iteration, thought=decision.thought, tool_name=None, tool_input={},
                    observation={"stop_reason": "Convergencia: 2 propuestas consecutivas sin acciones nuevas válidas "
                                                "y la evidencia ya cumple la condición de parada."},
                    decision="FINAL_ANSWER", planner_engine="stop_condition_convergence",
                    latency_ms=round((time.perf_counter() - t_step) * 1000, 2)))
                stop_condition = "OBJECTIVE_COMPLETED"
                break
            if action == "FINAL_ANSWER":
                guard = self._final_answer_guard(routing, state)
                if guard and f"guard:{guard}" not in executed:
                    executed.add(f"guard:{guard}")
                    consecutive_rejections += 1
                    steps.append(ReActStep(
                        iteration=iteration, thought=decision.thought, tool_name="stop_condition_guard",
                        tool_input={"proposed_action": "FINAL_ANSWER"},
                        observation={"rejected_final_answer": guard}, decision="CONTINUE", planner_engine=engine,
                        latency_ms=round((time.perf_counter() - t_step) * 1000, 2)))
                    continue
                steps.append(ReActStep(
                    iteration=iteration, thought=decision.thought, tool_name=None, tool_input={},
                    observation={"stop_reason": "Evidencia suficiente verificada por la condición de parada."},
                    decision="FINAL_ANSWER", planner_engine=engine,
                    latency_ms=round((time.perf_counter() - t_step) * 1000, 2)))
                stop_condition = "OBJECTIVE_COMPLETED"
                break

            # ---- Validate arguments / preconditions in code, then execute the real tool ----
            tool_input: dict[str, Any] = {}
            observation: Any
            if action == "graph_rag_multi_hop":
                entities = [e for e in (decision.graph_entities or routing.graph_entities) if e in self.graph_rag.graph]
                tool_input = {"query": req.query, "graph_entities": entities, "max_hops": 5}
            elif action == "mcp_consultar_orden_erp":
                oid = (decision.order_id or "").strip().upper() or self._order_candidate(routing, state, prior_context)
                tool_input = {"order_id": oid}
            elif action == "mcp_verificar_inventario_cd":
                sku = (decision.sku or "").strip().upper() or str((state.get("order") or {}).get("sku") or "")
                tool_input = {"sku": sku}
            else:
                target = (decision.order_id or "").strip().upper()
                if target not in state["orders"]:
                    target = (state.get("order") or {}).get("order_id") or target
                tool_input = {"order_id": target, "sku": (state["orders"].get(target) or {}).get("sku")}

            signature = f"{action}:{_compact(tool_input, 300)}"
            precondition_error: str | None = None
            if signature in executed:
                precondition_error = "Acción repetida con los mismos argumentos: rechazada para evitar bucles."
            elif action == "mcp_consultar_orden_erp" and not ORDER_RE.fullmatch(str(tool_input.get("order_id") or "")):
                precondition_error = "No hay un order_id válido (ORD-NNNN) para consultar."
            elif action == "mcp_verificar_inventario_cd" and not SKU_RE.fullmatch(tool_input.get("sku", "")):
                precondition_error = "No hay un SKU válido verificado para consultar inventario."
            elif action == "delegate_specialist_a2a" and not (
                (state["orders"].get(tool_input["order_id"]) or {}).get("found")
                and (state["inventories"].get(tool_input.get("sku") or "") or {}).get("found")
            ):
                precondition_error = "Delegación A2A rechazada: primero se requieren orden e inventario verificados vía MCP."
            elif action == "delegate_specialist_a2a" and state.get("graph") is None:
                precondition_error = ("Delegación A2A rechazada: el encargo incluye el impacto de la cadena, "
                                      "primero ejecuta graph_rag_multi_hop.")
            elif action == "delegate_specialist_a2a" and state.get("a2a_failed"):
                precondition_error = "El especialista A2A no está disponible en esta ejecución (ya falló)."
            elif action == "delegate_specialist_a2a" and tool_input["order_id"] in state["a2a_results"]:
                precondition_error = f"El especialista A2A ya evaluó {tool_input['order_id']}."

            if precondition_error:
                # Not added to `executed`: once the precondition is satisfied the same action becomes valid.
                consecutive_rejections += 1
                steps.append(ReActStep(
                    iteration=iteration, thought=decision.thought, tool_name=action, tool_input=tool_input,
                    observation={"precondition_rejected": precondition_error}, decision="CONTINUE",
                    planner_engine=engine, latency_ms=round((time.perf_counter() - t_step) * 1000, 2)))
                continue
            executed.add(signature)
            consecutive_rejections = 0

            if action == "graph_rag_multi_hop":
                state["graph"] = self.graph_rag.query_multi_hop(req.query, seed_ids=tool_input["graph_entities"])
                tool_input["graph_entities"] = state["graph"].query_entities
                observation = state["graph"].model_dump()
            elif action == "mcp_consultar_orden_erp":
                call = await self.mcp_client.call_tool("consultar_orden_erp", {"order_id": tool_input["order_id"]})
                mcp_calls.append(call)
                state["orders"][tool_input["order_id"]] = call.result
                if state["order"] is None:
                    state["order"] = call.result
                observation = call.result
            elif action == "mcp_verificar_inventario_cd":
                call = await self.mcp_client.call_tool("verificar_inventario_cd", {"sku": tool_input["sku"]})
                mcp_calls.append(call)
                state["inventories"][tool_input["sku"]] = call.result
                if state["inventory"] is None or tool_input["sku"] == (state.get("order") or {}).get("sku"):
                    state["inventory"] = call.result
                observation = call.result
            else:
                graph_impact = state["graph"].impact_summary if state.get("graph") else {}
                target_order = state["orders"][tool_input["order_id"]]
                target_inv = state["inventories"][tool_input["sku"]]
                a2a_trace, artifacts, res = await self._delegate_to_a2a_specialist(
                    target_order, target_inv, graph_impact, simulate_fault=req.simulate_fault)
                resilience_trace = res
                if res.fallback_activated:
                    state["a2a_failed"] = True
                    steps.append(ReActStep(
                        iteration=iteration,
                        thought=(decision.thought + " | Se detectó un fallo/timeout real del especialista A2A: activo la "
                                 "ruta de respaldo y detengo el ciclo sin reintentar indefinidamente."),
                        tool_name="delegate_specialist_a2a", tool_input=tool_input, observation=artifacts,
                        decision="FALLBACK_EXIT", planner_engine=engine,
                        latency_ms=round((time.perf_counter() - t_step) * 1000, 2)))
                    answer = self._supply_fallback_answer(state, res, artifacts)
                    return (answer, "completed_with_fallback", "FALLBACK_ROUTE_COMPLETED", steps, mcp_calls,
                            state["graph"], None, resilience_trace, self._supply_context(state, degraded=True))
                state["a2a_results"][tool_input["order_id"]] = artifacts
                if state["a2a"] is None:  # the first delegated order becomes the focus order of the answer
                    state["a2a"], state["a2a_artifacts"] = a2a_trace, artifacts
                    state["order"], state["inventory"] = target_order, target_inv
                observation = artifacts

            steps.append(ReActStep(
                iteration=iteration, thought=decision.thought, tool_name=action, tool_input=tool_input,
                observation=observation, decision="CONTINUE", planner_engine=engine,
                latency_ms=round((time.perf_counter() - t_step) * 1000, 2)))

        evidence = self._supply_evidence(state)
        answer_text, model_used, grounding = await self.llm.grounded_text(
            "final_answer_synthesis", prompts.GROUNDED_SYNTHESIS_SYSTEM_PROMPT, req.query, evidence,
            llm_trace, llm_fault)
        resilience_trace.llm_model_used = model_used or "deterministic_grounded_engine"
        resilience_trace.grounding_check = grounding
        header = ("### Respuesta del Agente Principal" if stop_condition == "OBJECTIVE_COMPLETED"
                  else "### Respuesta parcial (se alcanzó MAX_REACT_ITERATIONS)")
        body = answer_text or "Respuesta generada solo con evidencia verificada (sin síntesis LLM):"
        answer = f"{header}\n{body}\n\n### Evidencia verificada por herramientas\n{evidence}"
        return (answer, "completed", stop_condition, steps, mcp_calls, state["graph"], state.get("a2a"),
                resilience_trace, self._supply_context(state))

    def _supply_evidence(self, state: dict[str, Any]) -> str:
        lines: list[str] = []
        graph: GraphTraversalTrace | None = state.get("graph")
        if graph is not None:
            imp = graph.impact_summary
            if imp.get("no_entities_detected"):
                lines.append("- **GraphRAG:** no se identificaron entidades del grafo en la solicitud.")
            else:
                seeds = ", ".join(
                    f"{nid} ({self.graph_rag.graph.nodes[nid].get('name')})" for nid in graph.query_entities)
                lines.append(f"- **GraphRAG — entidades semilla:** {seeds}")
                for chain in graph.reasoning_paths[:5]:
                    lines.append(f"  - Recorrido: `{chain}`")
                lines.append(f"- **Proveedores en la cadena:** {'; '.join(imp.get('suppliers_in_path', [])) or 'ninguno'}")
                lines.append(f"- **Causa raíz (proveedor no operativo):** {'; '.join(imp.get('root_causes', [])) or 'ninguna detectada'}")
                lines.append("- **Órdenes afectadas:** " + (", ".join(
                    f"{o['order_id']} (USD {o['amount_usd']}, {o['status']})" for o in imp.get("affected_orders", [])) or "ninguna"))
                lines.append("- **Clientes afectados:** " + (", ".join(
                    f"{c['name']} ({c['tier']})" for c in imp.get("affected_clients", [])) or "ninguno"))
                lines.append(f"- **Bodegas de respaldo con stock (grafo):** {', '.join(imp.get('backup_warehouses', [])) or 'ninguna'}")
        orders = list(state.get("orders", {}).values()) or ([state["order"]] if state.get("order") else [])
        for order in orders:
            if order.get("found"):
                lines.append(
                    f"- **ERP vía MCP:** orden {order['order_id']} — cliente {order.get('client_name')} ({order.get('tier')}), "
                    f"SKU {order.get('sku')} x{order.get('quantity')}, monto USD {order.get('total_usd')}, estado {order.get('status')}, "
                    f"atraso {order.get('delay_hours')}h vs SLA {order.get('sla_limit_hours')}h, CD asignado {order.get('assigned_cd')}.")
            else:
                lines.append(f"- **ERP vía MCP:** la orden {order.get('order_id')} no existe en el ERP.")
        invs = list(state.get("inventories", {}).values()) or ([state["inventory"]] if state.get("inventory") else [])
        for inv in invs:
            if inv.get("found"):
                stock = ", ".join(f"{cd}: {d.get('available')} disp." for cd, d in inv.get("warehouses", {}).items())
                lines.append(f"- **Inventario WMS vía MCP ({inv.get('sku')}):** {stock}.")
            else:
                lines.append(f"- **Inventario WMS vía MCP:** SKU {inv.get('sku')} sin registro.")
        results = state.get("a2a_results") or ({"orden en foco": state["a2a_artifacts"]} if state.get("a2a_artifacts") else {})
        for oid, art in results.items():
            lines.append(
                f"- **Dictamen del Especialista A2A (OmniOps-SLA-Risk-Specialist) para {oid}:** {art.get('specialist_recommendation')} "
                f"(bodega óptima {art.get('optimal_backup_warehouse')}, {art.get('backup_available_units')} unidades disponibles, "
                f"multa SLA USD {art.get('sla_penalty_usd')}).")
        return "\n".join(lines) or "- Sin evidencia de herramientas."

    def _supply_fallback_answer(self, state: dict[str, Any], res: ResilienceTrace, artifacts: dict[str, Any]) -> str:
        return (
            "[MODO RESILIENTE - RUTA DE RESPALDO ACTIVADA]\n"
            f"Fallo externo detectado: **{res.fault_type}** tras {res.retries_attempted} reintento(s) acotado(s). "
            f"{artifacts.get('safe_action')}\n\n### Evidencia parcial verificada antes del fallo\n{self._supply_evidence(state)}"
        )

    @staticmethod
    def _supply_context(state: dict[str, Any], degraded: bool = False) -> dict[str, Any]:
        order = state.get("order") or {}
        art = state.get("a2a_artifacts") or {}
        ctx: dict[str, Any] = {}
        if order.get("found"):
            ctx.update({"last_order_id": order.get("order_id"), "last_sku": order.get("sku"),
                        "last_client_name": order.get("client_name"), "last_order_amount_usd": order.get("total_usd")})
        if art:
            ctx.update({"recommended_backup_cd": art.get("optimal_backup_warehouse"),
                        "last_sla_penalty_usd": art.get("sla_penalty_usd"),
                        "last_specialist_recommendation": art.get("specialist_recommendation")})
        graph: GraphTraversalTrace | None = state.get("graph")
        if graph is not None and graph.query_entities:
            ctx["last_graph_entities"] = graph.query_entities
        if degraded:
            ctx["degraded_mode"] = True
        return ctx

    # =========================================================================
    # ROUTE 2 WORKER: POLICY, CLAIMS & POST-SALE (Document RAG + MCP + HITL)
    # =========================================================================
    def _citations(self, chunks: list[RAGDocumentChunk], query: str) -> str:
        out = []
        for c in chunks:
            quote = " … ".join(self.doc_rag.best_sentences(c, query, n=2))
            out.append(f"  - **Fuente:** `{c.source_document}` — {c.section} (`{c.chunk_id}`, score={c.score}): _\"{quote}\"_")
        return "\n".join(out)

    async def _answer_from_documents(
        self, req: QueryRequest, chunks: list[RAGDocumentChunk], llm_trace: list[dict[str, Any]], llm_fault: str
    ) -> tuple[bool, str, str, str]:
        """Returns (supported, answer_text, engine, grounding_check)."""
        evidence = "\n".join(
            f'<fragmento chunk_id="{c.chunk_id}" fuente="{c.source_document}" seccion="{c.section}">\n{c.excerpt}\n</fragmento>'
            for c in chunks)
        user = f"<pregunta>{req.query}</pregunta>\n<fragmentos>\n{evidence}\n</fragmentos>"
        parsed, model = await self.llm.decide(
            "doc_rag_grounded_answer", prompts.DOC_RAG_SYSTEM_PROMPT, user, GroundedAnswer, llm_trace, llm_fault)
        if parsed is not None:
            bad = unsupported_numbers(parsed.answer, evidence + " " + req.query)
            if not bad:
                return parsed.supported, parsed.answer.strip(), f"vertex_structured_output:{model}", "passed"
            llm_trace.append({"task": "doc_rag_grounded_answer:grounding_check", "model": model, "ok": False,
                              "error": f"Cifras no respaldadas descartadas: {bad}", "latency_ms": 0.0})
        # Deterministic extractive fallback: abstain unless the query is within the documented domain.
        supported = bool(chunks) and self.doc_rag.has_domain_anchor(req.query) and chunks[0].score >= 0.08
        if not supported:
            return False, "", "deterministic_extractive_fallback", "llm_unavailable_deterministic_answer"
        extract = " ".join(self.doc_rag.best_sentences(chunks[0], req.query, n=2))
        return True, f"Según `{chunks[0].source_document}`: {extract}", "deterministic_extractive_fallback", \
            "llm_unavailable_deterministic_answer"

    async def _run_policy_claims_react_loop(
        self, req: QueryRequest, routing: RoutingDecision, request_id: str, prior_context: dict[str, Any],
        llm_trace: list[dict[str, Any]], llm_fault: str,
    ) -> tuple[str, str, str, str | None, list[ReActStep], list[MCPCallTrace], list[RAGDocumentChunk],
               ResilienceTrace, dict[str, Any]]:
        steps: list[ReActStep] = []
        mcp_calls: list[MCPCallTrace] = []
        res_trace = ResilienceTrace()
        order_id = (routing.order_ids or [None])[0] or (
            ORDER_RE.search(req.query).group(0).upper() if ORDER_RE.search(req.query) else None)
        wants_refund_execution = routing.intent == "refund_execution" and order_id is not None

        t1 = time.perf_counter()
        rag_chunks = self.doc_rag.retrieve(req.query, top_k=3)
        ms1 = round((time.perf_counter() - t1) * 1000, 2)

        if not wants_refund_execution:
            supported, text, engine, grounding = await self._answer_from_documents(req, rag_chunks, llm_trace, llm_fault)
            res_trace.llm_model_used = engine.split(":", 1)[-1] if engine.startswith("vertex") else engine
            res_trace.grounding_check = grounding
            steps.append(ReActStep(
                iteration=1,
                thought=("Consulta normativa/informativa: recupero fragmentos con RAG documental y verifico si "
                         "respaldan la respuesta; si no la respaldan, me abstengo."),
                tool_name="rag_documental_search", tool_input={"query": req.query, "top_k": 3},
                observation=[c.model_dump() for c in rag_chunks], decision="CONTINUE", latency_ms=ms1))
            steps.append(ReActStep(
                iteration=2,
                thought=("Los fragmentos respaldan la respuesta: respondo citando fuentes." if supported else
                         "Los fragmentos recuperados NO contienen la respuesta: me abstengo en vez de inventar."),
                tool_name=None, tool_input={},
                observation={"supported_by_documents": supported, "answer_engine": engine},
                decision="FINAL_ANSWER", planner_engine=engine, latency_ms=0.0))
            if supported:
                answer = (f"### Respuesta normativa respaldada por documentación oficial (RAG)\n{text}\n\n"
                          f"**Fragmentos y fuentes utilizadas:**\n{self._citations(rag_chunks, req.query)}")
                stop = "OBJECTIVE_COMPLETED"
            else:
                answer = ("### Sin respaldo documental — el agente se abstiene\n"
                          "La documentación oficial disponible (garantías y reembolsos, SLA logístico y protocolo de "
                          "seguridad) no contiene información para responder esta pregunta, por lo que no se entrega "
                          "una respuesta inventada.\n\n**Fragmentos revisados y descartados por no ser pertinentes:**\n"
                          f"{self._citations(rag_chunks, req.query)}")
                stop = "ABSTAINED_NO_DOCUMENT_SUPPORT"
            return (answer, "completed", stop, None, steps, mcp_calls, rag_chunks, res_trace,
                    {"last_policy_sources": [c.source_document for c in rag_chunks]})

        steps.append(ReActStep(
            iteration=1,
            thought=(f"El usuario solicita gestionar un reembolso para {order_id}. Primero recupero la normativa de "
                     "garantías y umbrales HITL antes de verificar la orden en el ERP."),
            tool_name="rag_documental_search", tool_input={"query": req.query, "top_k": 3},
            observation=[c.model_dump() for c in rag_chunks], decision="CONTINUE", latency_ms=ms1))

        t2 = time.perf_counter()
        mcp_order = await self.mcp_client.call_tool("consultar_orden_erp", {"order_id": order_id})
        mcp_calls.append(mcp_order)
        order_info = mcp_order.result
        ms2 = round((time.perf_counter() - t2) * 1000, 2)
        citations = self._citations(rag_chunks, req.query)

        if not order_info.get("found"):
            steps.append(ReActStep(
                iteration=2, thought=f"Consulté {order_id} vía MCP pero no existe en el ERP; detengo la ejecución.",
                tool_name="mcp_consultar_orden_erp", tool_input={"order_id": order_id}, observation=order_info,
                decision="FINAL_ANSWER", latency_ms=ms2))
            return (f"No es posible procesar el reclamo: la orden `{order_id}` no existe en el ERP corporativo. "
                    "No se ejecutó ninguna acción.", "completed", "OBJECTIVE_COMPLETED", None, steps, mcp_calls,
                    rag_chunks, res_trace, {"last_order_id": order_id})

        amount_usd = float(order_info.get("total_usd", 0.0))
        threshold = self.settings.hitl_refund_threshold_usd
        days = order_info.get("days_since_delivery")
        base_ctx = {"last_order_id": order_id, "last_order_amount_usd": amount_usd,
                    "last_client_name": order_info.get("client_name")}

        if days is None or int(days) > 180:
            steps.append(ReActStep(
                iteration=2, thought=f"La orden {order_id} tiene {days} días desde la entrega: fuera de la garantía "
                                     "legal de 180 días. No corresponde reembolso automático; detengo sin ejecutar.",
                tool_name="mcp_consultar_orden_erp", tool_input={"order_id": order_id}, observation=order_info,
                decision="FINAL_ANSWER", latency_ms=ms2))
            return (f"### Reembolso no procedente\nLa orden `{order_id}` registra {days} días desde la entrega, fuera de "
                    f"la garantía legal de 180 días.\n\n**Fuentes:**\n{citations}", "completed", "OBJECTIVE_COMPLETED",
                    None, steps, mcp_calls, rag_chunks, res_trace, base_ctx)

        if amount_usd > threshold:
            approval_id = f"hitl-{uuid.uuid4().hex[:10]}"
            hitl_payload = {
                "order_id": order_id, "client_name": order_info.get("client_name"), "sku": order_info.get("sku"),
                "amount_usd": amount_usd, "threshold_usd": threshold,
                "policy_source": "politica_reembolsos_y_garantias_v2026.md#sec2",
                "requested_action": "REEMBOLSO_GARANTIA",
            }
            self.store.create_hitl_approval(approval_id=approval_id, session_id=req.session_id,
                                            request_id=request_id, action_type="HIGH_VALUE_REFUND", payload=hitl_payload)
            steps.append(ReActStep(
                iteration=2,
                thought=(f"La orden {order_id} (USD {amount_usd:.2f}) supera el umbral autónomo de USD {threshold:.2f} "
                         "(regla aplicada en código, no negociable por prompt). Pauso y genero solicitud HITL."),
                tool_name="mcp_consultar_orden_erp", tool_input={"order_id": order_id}, observation=order_info,
                decision="PAUSE_FOR_HITL", latency_ms=ms2))
            answer = (
                "### Ejecución pausada — requiere aprobación humana (HITL)\n"
                f"- **Orden verificada vía MCP:** `{order_id}` (Cliente: {order_info.get('client_name')}, Producto: "
                f"`{order_info.get('sku')}`, {days} días desde la entrega — dentro de los 180 días de garantía legal).\n"
                f"- **Control avanzado:** el monto (**USD {amount_usd:.2f}**) supera el límite autónomo de "
                f"**USD {threshold:.2f}** (`politica_reembolsos_y_garantias_v2026.md`, Sección 2).\n"
                f"- **ID de aprobación pendiente:** `{approval_id}` (sesión `{req.session_id}` persistida en SQLite; "
                "reanudar con `POST /api/v1/approve`).\n\n"
                f"**Fuentes:**\n{citations}")
            return (answer, "awaiting_human_approval", "AWAITING_HUMAN_APPROVAL", approval_id, steps, mcp_calls,
                    rag_chunks, res_trace, {**base_ctx, "pending_approval_id": approval_id})

        steps.append(ReActStep(
            iteration=2,
            thought=(f"La orden {order_id} por USD {amount_usd:.2f} está dentro del umbral autónomo (<= USD {threshold:.2f}) "
                     f"y de la garantía legal ({days} <= 180 días). Continúo para registrar el reembolso vía MCP."),
            tool_name="mcp_consultar_orden_erp", tool_input={"order_id": order_id}, observation=order_info,
            decision="CONTINUE", latency_ms=ms2))

        t3 = time.perf_counter()
        ticket_args = {"order_id": order_id, "tipo_accion": "REEMBOLSO_AUTOMATICO_GARANTIA",
                       "monto_usd": amount_usd, "autorizado_por": "auto_policy_le_300_usd"}
        mcp_ticket = await self.mcp_client.call_tool("emitir_accion_postventa", ticket_args)
        mcp_calls.append(mcp_ticket)
        ticket_data = mcp_ticket.result
        steps.append(ReActStep(
            iteration=3, thought=f"Reembolso registrado vía MCP con ticket {ticket_data.get('ticket_id')}. Condición de parada alcanzada.",
            tool_name="mcp_emitir_accion_postventa", tool_input=ticket_args, observation=ticket_data,
            decision="FINAL_ANSWER", latency_ms=round((time.perf_counter() - t3) * 1000, 2)))
        answer = (
            "### Reembolso automático ejecutado\n"
            f"- **Orden:** `{order_id}` ({order_info.get('client_name')}) por **USD {amount_usd:.2f}**.\n"
            f"- **Respaldo normativo (RAG):** `politica_reembolsos_y_garantias_v2026.md` autoriza ejecución automática "
            f"para montos <= USD {threshold:.2f} dentro de los 180 días de garantía legal.\n"
            f"- **Ticket ERP emitido vía MCP:** `{ticket_data.get('ticket_id')}`.\n\n**Fuentes:**\n{citations}")
        return (answer, "completed", "OBJECTIVE_COMPLETED", None, steps, mcp_calls, rag_chunks, res_trace,
                {**base_ctx, "last_ticket_id": ticket_data.get("ticket_id")})

    # =========================================================================
    # ROUTE 3 WORKER: PERSISTENT MEMORY SESSION CONTINUATION
    # =========================================================================
    async def _run_session_followup(
        self, req: QueryRequest, prior_context: dict[str, Any], llm_trace: list[dict[str, Any]], llm_fault: str
    ) -> tuple[str, str, list[ReActStep], list[MCPCallTrace], dict[str, Any]]:
        steps: list[ReActStep] = []
        mcp_calls: list[MCPCallTrace] = []
        last_order = prior_context.get("last_order_id")
        t1 = time.perf_counter()
        live_order: dict[str, Any] = {}
        if last_order:
            mcp_check = await self.mcp_client.call_tool("consultar_orden_erp", {"order_id": str(last_order)})
            mcp_calls.append(mcp_check)
            live_order = mcp_check.result
        steps.append(ReActStep(
            iteration=1,
            thought=(f"Recupero de la memoria persistente SQLite el estado de la sesión '{req.session_id}' "
                     f"(orden={last_order}) y verifico su estado vivo en el ERP vía MCP."),
            tool_name="mcp_consultar_orden_erp" if last_order else "memory_state_lookup",
            tool_input={"order_id": last_order} if last_order else {"session_id": req.session_id},
            observation={"persisted_context": prior_context, "live_erp": live_order},
            decision="CONTINUE", latency_ms=round((time.perf_counter() - t1) * 1000, 2)))

        remembered = (
            f"- **Orden en seguimiento:** `{last_order}` (Cliente: {prior_context.get('last_client_name') or live_order.get('client_name', 'N/A')}).\n"
            f"- **Monto registrado:** USD {prior_context.get('last_order_amount_usd') or live_order.get('total_usd', 'N/A')}.\n"
            f"- **Bodega alterna recomendada:** `{prior_context.get('recommended_backup_cd', 'N/A')}` | "
            f"**Multa SLA calculada:** USD {prior_context.get('last_sla_penalty_usd', 'N/A')}.\n"
            f"- **Aprobación HITL:** `{prior_context.get('pending_approval_id') or 'Ninguna pendiente'}` "
            f"(resolución: {prior_context.get('hitl_resolution', 'N/A')}) | "
            f"**Último ticket emitido:** `{prior_context.get('last_ticket_id', 'Ninguno')}`.\n"
            f"- **Estado vivo ERP (MCP):** {live_order.get('status', 'N/A')}."
        )
        evidence = f"<estado_persistido>{_compact(prior_context, 1500)}</estado_persistido>\n<erp_vivo>{_compact(live_order, 600)}</erp_vivo>"
        text, model, grounding = await self.llm.grounded_text(
            "memory_followup_answer", prompts.MEMORY_SYSTEM_PROMPT, req.query, evidence, llm_trace, llm_fault)
        steps.append(ReActStep(
            iteration=2, thought="El estado persistido responde la pregunta de seguimiento; emito la respuesta final.",
            tool_name=None, tool_input={}, observation={"grounding_check": grounding},
            decision="FINAL_ANSWER", planner_engine=f"vertex_structured_output:{model}" if text else "deterministic_template",
            latency_ms=0.0))
        answer = (f"### Hilo retomado desde memoria persistente (`{req.session_id}`)\n"
                  f"{text + chr(10) + chr(10) if text else ''}**Estado recordado (SQLite):**\n{remembered}")
        return answer, "OBJECTIVE_COMPLETED", steps, mcp_calls, {}

    # =========================================================================
    # 4. RESUME INTERRUPTED SESSION AFTER HUMAN-IN-THE-LOOP DECISION
    # =========================================================================
    async def resume_after_approval(
        self, req: ApprovalRequest, principal: AuthenticatedPrincipal | None = None
    ) -> QueryResponse:
        t_start = time.perf_counter()
        request_id = f"req-hitl-{uuid.uuid4().hex[:10]}"

        approval = self.store.get_hitl_approval(req.approval_id)
        if not approval:
            raise ValueError(f"Solicitud de aprobación '{req.approval_id}' no existe.")
        if approval["session_id"] != req.session_id:
            raise ValueError("El session_id no coincide con la aprobación registrada.")
        if approval["status"] != "PENDING":
            raise ValueError(f"La solicitud '{req.approval_id}' ya fue resuelta previamente ({approval['status']}).")

        resolved = self.store.resolve_hitl_approval(
            approval_id=req.approval_id, approved=req.approved, reviewer=req.reviewer, notes=req.notes)
        assert resolved is not None
        payload = resolved["payload"]
        order_id = str(payload["order_id"])
        amount_usd = float(payload["amount_usd"])

        prior_context = dict(self.store.get_session(req.session_id).get("context", {}))
        react_steps: list[ReActStep] = []
        mcp_calls: list[MCPCallTrace] = []

        if req.approved:
            t_mcp = time.perf_counter()
            args = {"order_id": order_id, "tipo_accion": "REEMBOLSO_APROBADO_HITL", "monto_usd": amount_usd,
                    "autorizado_por": req.reviewer}
            mcp_ticket = await self.mcp_client.call_tool("emitir_accion_postventa", args)
            mcp_calls.append(mcp_ticket)
            ticket_info = mcp_ticket.result
            react_steps.append(ReActStep(
                iteration=1,
                thought=(f"El supervisor '{req.reviewer}' aprobó '{req.approval_id}'. Reanudo el hilo '{req.session_id}' "
                         f"y ejecuto el desembolso de USD {amount_usd:.2f} vía MCP."),
                tool_name="mcp_emitir_accion_postventa", tool_input=args, observation=ticket_info,
                decision="FINAL_ANSWER", latency_ms=round((time.perf_counter() - t_mcp) * 1000, 2)))
            ticket_id = ticket_info.get("ticket_id")
            new_ctx = {**prior_context, "hitl_resolution": "APPROVED", "approved_by": req.reviewer,
                       "last_ticket_id": ticket_id, "pending_approval_id": None}
            answer = (
                f"### Flujo reanudado y ejecutado tras aprobación humana (`{req.approval_id}`)\n"
                f"- **Sesión retomada:** `{req.session_id}` | **Orden:** `{order_id}` ({payload.get('client_name')}).\n"
                f"- **Decisión supervisor (`{req.reviewer}`):** APROBADO ({req.notes or 'Conforme a política Sección 2'}).\n"
                f"- **Acción ejecutada vía MCP:** reembolso emitido por **USD {amount_usd:.2f}** con ticket ERP `{ticket_id}`.")
            stop_cond = "HITL_APPROVED_AND_EXECUTED"
        else:
            react_steps.append(ReActStep(
                iteration=1,
                thought=(f"El supervisor '{req.reviewer}' rechazó '{req.approval_id}'. Cancelo la emisión del reembolso "
                         "sin invocar herramientas de pago en el ERP."),
                tool_name=None, tool_input={}, observation={"approval_status": "REJECTED", "reviewer": req.reviewer},
                decision="FINAL_ANSWER", latency_ms=0.1))
            new_ctx = {**prior_context, "hitl_resolution": "REJECTED", "approved_by": req.reviewer,
                       "pending_approval_id": None}
            answer = (
                f"### Solicitud rechazada por control humano (`{req.approval_id}`)\n"
                f"- **Sesión retomada:** `{req.session_id}` | **Orden:** `{order_id}`.\n"
                f"- **Decisión supervisor (`{req.reviewer}`):** RECHAZADO ({req.notes or 'No cumple criterios excepcionales'}). "
                "No se realizó ningún cargo ni reembolso en el ERP.")
            stop_cond = "HITL_REJECTED_NO_ACTION"

        self.store.save_session(
            session_id=req.session_id, context=new_ctx,
            turn_entry={"request_id": request_id, "approval_id": req.approval_id, "approved": req.approved,
                        "answer_preview": answer[:240]},
            status="ACTIVE")

        total_ms = round((time.perf_counter() - t_start) * 1000, 2)
        resp = QueryResponse(
            request_id=request_id, session_id=req.session_id, status="completed",
            selected_route="hitl_approval_resumption", stop_condition=stop_cond, answer=answer,
            pending_approval_id=None, cache_hit=False, total_latency_ms=total_ms, react_steps=react_steps,
            mcp_calls=mcp_calls,
            security=SecurityEvent(
                authorized=True,
                auth_mechanism=principal.auth_mechanism if principal else "google_oauth2",
                principal_masked=principal.principal_masked if principal else "authenticated",
                guardrail_triggered=False),
            resilience=ResilienceTrace(), memory_context_used=prior_context)
        self.metrics.record(route="hitl_approval_resumption", latency_ms=total_ms, cache_hit=False)
        self.store.record_execution_log(resp.model_dump())
        return resp
