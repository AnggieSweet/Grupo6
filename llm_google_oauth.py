"""Google OAuth 2.0 Credential Provider for Vertex AI Gemini & Token Verification (Zero API Keys)."""

from __future__ import annotations

import shutil
import subprocess
import time
from typing import Any

import google.auth
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import id_token as google_id_token
from google.oauth2.credentials import Credentials as OAuth2Credentials
from google import genai
import httpx

from app.config import Settings

GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")

_cached_adc_token: tuple[float, OAuth2Credentials] | None = None


def acquire_google_oauth_credentials() -> OAuth2Credentials:
    """
    Obtain live Google OAuth 2.0 credentials without static API keys:
    1. Try Application Default Credentials (ADC / Cloud Run metadata server).
    2. Fallback to active `gcloud auth print-access-token` OAuth user session.
    """
    global _cached_adc_token
    now = time.time()
    if _cached_adc_token and (now - _cached_adc_token[0]) < 240:
        return _cached_adc_token[1]

    # Path 1: Standard Google ADC (OAuth user or attached Service Account)
    try:
        creds, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        if not creds.valid:
            creds.refresh(GoogleAuthRequest())
        if creds.token:
            oauth_creds = OAuth2Credentials(token=creds.token)
            _cached_adc_token = (now, oauth_creds)
            return oauth_creds
    except Exception:
        pass

    # Path 2: Active gcloud CLI Google OAuth session
    gcloud_bin = (
        shutil.which("gcloud")
        or shutil.which("gcloud.cmd")
        or "gcloud"
    )
    proc = subprocess.run(
        [gcloud_bin, "auth", "print-access-token"],
        capture_output=True,
        text=True,
        timeout=10,
        shell=(gcloud_bin == "gcloud"),
        check=False,
    )
    token = proc.stdout.strip()
    if proc.returncode == 0 and token:
        oauth_creds = OAuth2Credentials(token=token)
        _cached_adc_token = (now, oauth_creds)
        return oauth_creds

    raise RuntimeError(
        "No se pudieron obtener credenciales Google OAuth activas (ejecute `gcloud auth login` o `gcloud auth application-default login`)."
    )


def verify_google_oauth_bearer_token(
    raw_token: str, expected_client_id: str = "", allowed_domains: tuple[str, ...] = ()
) -> dict[str, Any]:
    """
    Verify an incoming Bearer token against Google OAuth 2.0:
    - Supports Google OIDC ID Tokens (JWT with 3 dot-separated segments) via cryptographic signature check.
    - Supports Google OAuth 2.0 Access Tokens (`ya29....`) via Google's official tokeninfo endpoint.
    Returns verified claims {'email': ..., 'auth_type': 'google_oauth2_id_token'|'google_oauth2_access_token'}.
    Raises ValueError if invalid, expired, or unauthorized.
    """
    # Case A: JWT ID Token (header.payload.signature)
    if raw_token.count(".") == 2 and not raw_token.startswith("ya29."):
        try:
            claims = google_id_token.verify_oauth2_token(
                raw_token,
                GoogleAuthRequest(),
                audience=expected_client_id or None,
            )
        except Exception as exc:
            raise ValueError(f"Google ID Token inválido: {exc}") from exc

        iss = str(claims.get("iss", ""))
        if iss not in GOOGLE_ISSUERS:
            raise ValueError(f"Emisor OAuth no reconocido: {iss}")
        if not claims.get("email_verified"):
            raise ValueError("El correo del Google ID Token no está verificado.")
        email = str(claims.get("email", "")).strip().lower()
        if not email:
            raise ValueError("Google ID Token sin claim 'email'.")
        _enforce_domain_allowlist(email, allowed_domains)
        return {
            "email": email,
            "sub": str(claims.get("sub", "")),
            "auth_type": "google_oauth2_id_token",
        }

    # Case B: Google OAuth 2.0 Access Token (e.g., ya29.*)
    resp = httpx.get(
        "https://oauth2.googleapis.com/tokeninfo",
        params={"access_token": raw_token},
        timeout=6.0,
    )
    if resp.status_code != 200:
        raise ValueError("Google OAuth 2.0 Access Token inválido, expirado o revocado.")

    info = resp.json()
    if str(info.get("email_verified", "")).lower() != "true":
        raise ValueError("El token OAuth no posee un email verificado en Google.")
    if int(info.get("expires_in", "0")) <= 0:
        raise ValueError("El token Google OAuth ha expirado.")
    if expected_client_id and info.get("aud") != expected_client_id and info.get("azp") != expected_client_id:
        raise ValueError("El Client ID (aud/azp) del token OAuth no coincide con GOOGLE_OAUTH_CLIENT_ID.")

    email = str(info.get("email", "")).strip().lower()
    _enforce_domain_allowlist(email, allowed_domains)
    return {
        "email": email,
        "sub": str(info.get("sub", "")),
        "auth_type": "google_oauth2_access_token",
    }


def _enforce_domain_allowlist(email: str, allowed_domains: tuple[str, ...]) -> None:
    if not allowed_domains:
        return
    domain = email.split("@")[-1].lower() if "@" in email else ""
    if domain not in {d.lower().lstrip("@") for d in allowed_domains}:
        raise ValueError(f"Dominio '{domain}' no autorizado por la política OAuth.")


FAULT_INJECTION_MODEL = "gemini-modelo-inexistente-fault-injection"


class VertexGeminiOAuthEngine:
    """Invokes Gemini on Vertex AI authenticated strictly via Google OAuth 2.0 credentials."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: genai.Client | None = None
        self._client_ts: float = 0.0

    def _get_client(self) -> genai.Client:
        # Re-create the client when the cached OAuth access token may have rotated (< 4 min).
        if self._client is None or (time.time() - self._client_ts) > 230:
            self._client = genai.Client(
                vertexai=True,
                project=self.settings.google_cloud_project,
                location=self.settings.vertex_location,
                credentials=acquire_google_oauth_credentials(),
            )
            self._client_ts = time.time()
        return self._client

    def generate_structured(
        self,
        model_name: str,
        system_instruction: str,
        user_prompt: str,
        schema: type,
    ) -> Any:
        """Structured Output (JSON Schema enforced by Vertex AI) parsed into the given Pydantic model."""
        from google.genai import types  # local import keeps module import light

        response = self._get_client().models.generate_content(
            model=model_name,
            contents=user_prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                response_schema=schema,
                temperature=0.0,
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
        parsed = response.parsed
        if parsed is None:
            raise RuntimeError(f"Vertex AI ({model_name}) no devolvió JSON válido para {schema.__name__}.")
        return parsed

    def generate_grounded_summary(
        self, system_instruction: str, grounded_facts: str, use_fallback_model: bool = False
    ) -> tuple[str, str]:
        """Generate concise Spanish synthesis strictly grounded on tool observations. Returns (text, model_used)."""
        client = self._get_client()
        model_name = (
            self.settings.gemini_fallback_model
            if use_fallback_model
            else self.settings.gemini_model
        )
        prompt = (
            f"{system_instruction}\n\n"
            "REGLA ESTRICTA: Usa ÚNICAMENTE los datos, montos, códigos de orden, tickets, rutas de grafo "
            "y fuentes documentales listados a continuación. Conserva exactamente todos los IDs y cifras en USD.\n\n"
            f"DATOS VERIFICADOS POR HERRAMIENTAS:\n{grounded_facts}"
        )
        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
        )
        text = (response.text or "").strip()
        if not text:
            raise RuntimeError(f"Respuesta vacía desde Vertex AI ({model_name}).")
        return text, model_name
