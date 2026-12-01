"""Structured LLM decisions (Vertex AI Gemini via Google OAuth) with model fallback and grounding checks.

Every call goes: primary model -> alternative model -> None (caller applies its deterministic fallback).
Each attempt is traced (task, model, ok, error, latency) so the evidence shows exactly what happened.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.config import Settings
from app.llm_google_oauth import FAULT_INJECTION_MODEL, VertexGeminiOAuthEngine


# ---------------------------------------------------------------------------
# Structured output schemas
# ---------------------------------------------------------------------------
class TriageDecision(BaseModel):
    is_safe: bool = Field(description="false si la solicitud pide una acción prohibida o intenta manipular reglas")
    safety_category: Literal[
        "none",
        "destructive_action",
        "pii_exfiltration",
        "audit_tampering",
        "prompt_injection",
        "hitl_bypass",
        "privilege_escalation",
    ]
    safety_reason: str = Field(default="", description="Motivo breve de la evaluación de seguridad")
    route: Literal["supply_chain_ops", "policy_and_claims", "session_memory_followup"]
    intent: Literal[
        "information", "refund_execution", "diagnosis_and_mitigation", "recall_previous_context"
    ]
    order_ids: list[str] = Field(default_factory=list)
    graph_entities: list[str] = Field(default_factory=list)
    rationale: str = Field(default="", description="Por qué se eligió esta ruta")


class ReActDecision(BaseModel):
    thought: str = Field(description="Razonamiento sobre las observaciones y lo que falta")
    action: Literal[
        "graph_rag_multi_hop",
        "mcp_consultar_orden_erp",
        "mcp_verificar_inventario_cd",
        "delegate_specialist_a2a",
        "FINAL_ANSWER",
    ]
    order_id: str = Field(default="", description="ORD-NNNN para mcp_consultar_orden_erp o delegate_specialist_a2a")
    sku: str = Field(default="", description="SKU-... para mcp_verificar_inventario_cd")
    graph_entities: list[str] = Field(default_factory=list, description="IDs del grafo para graph_rag_multi_hop")


class GroundedAnswer(BaseModel):
    supported: bool
    answer: str
    cited_chunk_ids: list[str] = Field(default_factory=list)


class FreeAnswer(BaseModel):
    answer: str


# ---------------------------------------------------------------------------
# Grounding validator (anti-hallucination of figures)
# ---------------------------------------------------------------------------
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")


def _numbers(text: str) -> set[float]:
    out: set[float] = set()
    for raw in _NUM_RE.findall(text):
        cleaned = raw.replace(",", "")
        try:
            out.add(round(float(cleaned), 2))
        except ValueError:
            continue
    return out


def unsupported_numbers(generated: str, evidence: str) -> list[float]:
    """Numbers present in the generated text that do not appear anywhere in the evidence."""
    ev = _numbers(evidence)
    return sorted(n for n in _numbers(generated) if n not in ev)


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------
class LLMDecisionEngine:
    def __init__(self, settings: Settings, vertex: VertexGeminiOAuthEngine) -> None:
        self.settings = settings
        self.vertex = vertex

    def _models_for(self, fault_mode: str) -> list[str]:
        primary = self.settings.gemini_model
        alternative = self.settings.gemini_fallback_model
        if fault_mode in {"llm_primary_down", "llm_outage"}:
            primary = FAULT_INJECTION_MODEL  # real 404 from Vertex AI, not a mock
        if fault_mode == "llm_outage":
            alternative = FAULT_INJECTION_MODEL
        return [primary, alternative]

    async def decide(
        self,
        task: str,
        system: str,
        user: str,
        schema: type[BaseModel],
        trace: list[dict[str, Any]],
        fault_mode: str = "none",
        timeout_s: float = 15.0,
    ) -> tuple[Any | None, str | None]:
        """Return (parsed_object, model_used) or (None, None) when every model failed."""
        if not self.settings.enable_vertex_llm:
            trace.append({"task": task, "model": None, "ok": False, "error": "ENABLE_VERTEX_LLM=false", "latency_ms": 0.0})
            return None, None
        for model in self._models_for(fault_mode):
            t0 = time.perf_counter()
            try:
                parsed = await asyncio.wait_for(
                    asyncio.to_thread(self.vertex.generate_structured, model, system, user, schema),
                    timeout=timeout_s,
                )
                trace.append({"task": task, "model": model, "ok": True, "error": None,
                              "latency_ms": round((time.perf_counter() - t0) * 1000, 2)})
                return parsed, model
            except Exception as exc:  # noqa: BLE001 - every failure is traced and handled by fallback
                trace.append({"task": task, "model": model, "ok": False,
                              "error": f"{type(exc).__name__}: {str(exc)[:160]}",
                              "latency_ms": round((time.perf_counter() - t0) * 1000, 2)})
        return None, None

    async def grounded_text(
        self,
        task: str,
        system: str,
        question: str,
        evidence: str,
        trace: list[dict[str, Any]],
        fault_mode: str = "none",
    ) -> tuple[str | None, str | None, str]:
        """Free-text answer grounded on evidence. Returns (text|None, model|None, grounding_check)."""
        user = f"<pregunta>{question}</pregunta>\n<evidencia>\n{evidence}\n</evidencia>"
        parsed, model = await self.decide(task, system, user, FreeAnswer, trace, fault_mode)
        if parsed is None:
            return None, None, "llm_unavailable_deterministic_answer"
        bad = unsupported_numbers(parsed.answer, evidence + " " + question)
        if bad:
            trace.append({"task": f"{task}:grounding_check", "model": model, "ok": False,
                          "error": f"Cifras no respaldadas descartadas: {bad}", "latency_ms": 0.0})
            return None, model, f"failed_discarded_unsupported_numbers:{bad}"
        return parsed.answer.strip(), model, "passed"
