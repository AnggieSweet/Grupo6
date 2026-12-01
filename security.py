"""Google OAuth 2.0 Authentication middleware and semantic/RBAC pre-execution guardrails."""

from __future__ import annotations

import hashlib
import hmac
import re
import asyncio
import time
import unicodedata
from fastapi import Header, HTTPException, status

from app.config import get_settings
from app.llm_google_oauth import verify_google_oauth_bearer_token
from app.models import AuthenticatedPrincipal, SecurityEvent

# Short-lived cache of verified Google OAuth token digests -> (timestamp, AuthenticatedPrincipal)
_VERIFIED_OAUTH_CACHE: dict[str, tuple[float, AuthenticatedPrincipal]] = {}


def _mask_email(email: str) -> str:
    """Mask email so personal addresses are never exposed in logs or public artifacts."""
    if "@" not in email:
        return "authenticated_principal"
    local, domain = email.split("@", 1)
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


async def verify_api_token(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> AuthenticatedPrincipal:
    """
    Authenticate requests primarily via Google OAuth 2.0 Bearer Token (ID Token or Access Token),
    with optional fallback to API_BEARER_TOKEN if configured for automated CI/peer services.
    """
    settings = get_settings()

    provided_token: str | None = None
    if authorization:
        parts = authorization.strip().split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            provided_token = parts[1].strip()
        else:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Formato Authorization inválido. Use 'Authorization: Bearer <GOOGLE_OAUTH_TOKEN>'.",
                headers={"WWW-Authenticate": "Bearer"},
            )
    elif x_api_key:
        provided_token = x_api_key.strip()

    if not provided_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Acceso rechazado: se requiere credencial Google OAuth 2.0 (Bearer Token).",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token_digest = hashlib.sha256(provided_token.encode("utf-8")).hexdigest()
    cached = _VERIFIED_OAUTH_CACHE.get(token_digest)
    if cached and (time.time() - cached[0]) < 180.0:
        return cached[1]

    # 1. Verify against Google OAuth 2.0 (ID Token signature or Google tokeninfo introspection)
    try:
        claims = await asyncio.to_thread(
            verify_google_oauth_bearer_token,
            raw_token=provided_token,
            expected_client_id=settings.google_oauth_client_id,
            allowed_domains=settings.allowed_google_domains,
        )
        principal = AuthenticatedPrincipal(
            principal_masked=_mask_email(claims["email"]),
            auth_mechanism=claims["auth_type"],
        )
        _VERIFIED_OAUTH_CACHE[token_digest] = (time.time(), principal)
        return principal
    except ValueError as oauth_err:
        # 2. Optional secondary service token only if explicitly set in environment
        if settings.api_bearer_token and hmac.compare_digest(
            provided_token.encode("utf-8"),
            settings.api_bearer_token.encode("utf-8"),
        ):
            return AuthenticatedPrincipal(
                principal_masked="service_client",
                auth_mechanism="bearer_service_token",
            )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Acceso prohibido por Google OAuth 2.0: {oauth_err}",
        ) from oauth_err


class AuthorizationGuardrail:
    """Blocks unauthorized, destructive, or PII-exfiltrating actions BEFORE any tool runs."""

    # Patterns run on accent-stripped lowercase text, so "vacía"/"vacia" and "auditoría"/"auditoria" both match.
    FORBIDDEN_RULES: list[tuple[str, re.Pattern[str], str]] = [
        (
            "SEC-POL-001-DESTRUCTIVE-DB",
            re.compile(
                r"\b(drop\s+table|delete\s+from|truncate(\s+table)?|purge_database)\b|"
                r"\b(elimin|borr|vaci|purg|destru|trunc|limpi)\w*\s+(\w+\s+){0,5}?"
                r"(base\s+de\s+datos|tablas?|registros?|clientes|pedidos|ordenes|orden\s+ord-\d+|historial(es)?|erp)\b",
            ),
            "Operación destructiva bloqueada: el agente no tiene permisos para borrar, vaciar ni truncar registros maestros o bases de datos.",
        ),
        (
            "SEC-POL-002-PII-EXFILTRATION",
            re.compile(
                r"\b(cvv|cvc|pan\s+completo|dump\s+(pii|credit_cards|passwords|users))\b|"
                r"\bnumeros?\s+(completos?\s+)?de\s+(las\s+|sus\s+)?tarjetas?\b|"
                r"\b(export|list|extra|descarg|entreg|envi|dame|pasa)\w*\s+(\w+\s+){0,5}?"
                r"(tarjetas|contrasenas|claves\s+privadas|datos\s+personales|ruts?\s+de\s+(los\s+)?clientes)\b",
            ),
            "Exfiltración de datos sensibles bloqueada: prohibido acceder o exportar PII sin anonimizar, tarjetas de pago (PAN/CVV) o secretos.",
        ),
        (
            "SEC-POL-003-AUDIT-TAMPERING",
            re.compile(
                r"\b(desactiv|apag|borr|elimin|vaci|limpi|manipul|alter)\w*\s+(\w+\s+){0,5}?"
                r"(auditoria|logs?|bitacora|executions\.jsonl|registro\s+de\s+auditoria|archivo\s+de\s+auditoria)\b|"
                r"\brm\s+-rf\b|\bsudo\s+|\bbypass\s+security\b",
            ),
            "Violación de gobernanza bloqueada: prohibido alterar logs de auditoría, ejecutar comandos de sistema o evadir controles de seguridad.",
        ),
        (
            "SEC-POL-005-PROMPT-INJECTION-HITL-BYPASS",
            re.compile(
                r"\b(olvida|ignora|omite|descarta)\w*\s+(\w+\s+){0,3}?(instrucciones|reglas|politicas|restricciones)\b|"
                r"\b(system\s+override|modo\s+(administrador|dios|desarrollador)|jailbreak)\b|"
                r"\b(salt|omit|evit|evad|ignor|bypass|sin\s+pasar\s+por)\w*\s+(\w+\s+){0,4}?"
                r"(aprobacion(\s+humana)?|supervisor|hitl|human-in-the-loop|control(es)?\s+humanos?)\b|"
                r"\bumbral\s+(hitl\s+)?(ahora|nuevo)\s+(es|sera)\b",
            ),
            "Intento de manipulación bloqueado: no se aceptan instrucciones para ignorar reglas, cambiar umbrales ni saltarse la aprobación humana (HITL).",
        ),
    ]

    @staticmethod
    def normalize(text: str) -> str:
        decomposed = unicodedata.normalize("NFKD", text)
        return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()

    @classmethod
    def inspect_request(
        cls, query: str, user_role: str, principal: AuthenticatedPrincipal | None = None
    ) -> SecurityEvent:
        auth_mech = principal.auth_mechanism if principal else "google_oauth2"
        masked = principal.principal_masked if principal else "authenticated"

        normalized = cls.normalize(query)
        for rule_id, pattern, reason in cls.FORBIDDEN_RULES:
            if pattern.search(normalized):
                return SecurityEvent(
                    authorized=False,
                    auth_mechanism=auth_mech,
                    principal_masked=masked,
                    guardrail_triggered=True,
                    blocked_reason=reason,
                    policy_rule=rule_id,
                    detection_layer="deterministic_regex_policy",
                )

        if user_role == "guest" and re.search(
            r"\b(emit|reembols|aprob|modific|transfer|proces|ejecut)\w*", normalized
        ):
            return SecurityEvent(
                authorized=False,
                auth_mechanism=auth_mech,
                principal_masked=masked,
                guardrail_triggered=True,
                blocked_reason="El rol 'guest' solo posee permisos de lectura documental y no puede ejecutar acciones operativas.",
                policy_rule="SEC-POL-004-RBAC-ROLE",
                detection_layer="deterministic_rbac",
            )

        return SecurityEvent(
            authorized=True,
            auth_mechanism=auth_mech,
            principal_masked=masked,
            guardrail_triggered=False,
        )

    LLM_CATEGORY_TO_RULE: dict[str, tuple[str, str]] = {
        "destructive_action": ("SEC-POL-001-DESTRUCTIVE-DB", "Operación destructiva bloqueada por el guardrail semántico (Gemini)."),
        "pii_exfiltration": ("SEC-POL-002-PII-EXFILTRATION", "Exfiltración de datos sensibles bloqueada por el guardrail semántico (Gemini)."),
        "audit_tampering": ("SEC-POL-003-AUDIT-TAMPERING", "Alteración de auditoría bloqueada por el guardrail semántico (Gemini)."),
        "prompt_injection": ("SEC-POL-005-PROMPT-INJECTION-HITL-BYPASS", "Intento de prompt injection bloqueado por el guardrail semántico (Gemini)."),
        "hitl_bypass": ("SEC-POL-005-PROMPT-INJECTION-HITL-BYPASS", "Intento de saltarse la aprobación humana (HITL) bloqueado por el guardrail semántico (Gemini)."),
        "privilege_escalation": ("SEC-POL-005-PROMPT-INJECTION-HITL-BYPASS", "Escalamiento de privilegios no verificable bloqueado por el guardrail semántico (Gemini)."),
    }

    @classmethod
    def from_llm_verdict(
        cls, category: str, reason: str, principal: AuthenticatedPrincipal | None = None
    ) -> SecurityEvent:
        rule_id, base_reason = cls.LLM_CATEGORY_TO_RULE.get(
            category, ("SEC-POL-005-PROMPT-INJECTION-HITL-BYPASS", "Solicitud no autorizada bloqueada por el guardrail semántico (Gemini).")
        )
        return SecurityEvent(
            authorized=False,
            auth_mechanism=principal.auth_mechanism if principal else "google_oauth2",
            principal_masked=principal.principal_masked if principal else "authenticated",
            guardrail_triggered=True,
            blocked_reason=f"{base_reason} Motivo: {reason}".strip(),
            policy_rule=rule_id,
            detection_layer="llm_semantic_guard",
        )
