"""Centralized configuration loaded from environment variables (Google OAuth 2.0 native, zero hardcoded secrets)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    app_name: str
    app_env: str
    api_host: str
    api_port: int
    specialist_host: str
    specialist_port: int
    specialist_a2a_url: str
    google_auth_mode: str
    google_oauth_client_id: str
    allowed_google_domains: tuple[str, ...]
    api_bearer_token: str
    sqlite_db_path: Path
    execution_log_path: Path
    docs_dir: Path
    max_react_iterations: int
    tool_timeout_seconds: float
    hitl_refund_threshold_usd: float
    enable_response_cache: bool
    google_cloud_project: str
    vertex_location: str
    gemini_model: str
    gemini_fallback_model: str
    enable_vertex_llm: bool


def get_settings() -> Settings:
    """Load runtime settings from environment variables."""
    specialist_port = int(os.getenv("SPECIALIST_PORT", "8001"))
    specialist_host = os.getenv("SPECIALIST_HOST", "127.0.0.1")
    specialist_url = os.getenv(
        "SPECIALIST_A2A_URL",
        f"http://{specialist_host}:{specialist_port}",
    )
    data_dir = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
    logs_dir = Path(os.getenv("LOGS_DIR", str(BASE_DIR / "logs")))
    data_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)

    raw_domains = os.getenv("ALLOWED_GOOGLE_DOMAINS", "").strip()
    domains = tuple(d.strip() for d in raw_domains.split(",") if d.strip())

    return Settings(
        app_name=os.getenv("APP_NAME", "OmniOps Multi-Agent System"),
        app_env=os.getenv("APP_ENV", "production"),
        api_host=os.getenv("API_HOST", "0.0.0.0"),
        api_port=int(os.getenv("PORT", os.getenv("API_PORT", "8000"))),
        specialist_host=specialist_host,
        specialist_port=specialist_port,
        specialist_a2a_url=specialist_url.rstrip("/"),
        google_auth_mode=os.getenv("GOOGLE_AUTH_MODE", "google_oauth"),
        google_oauth_client_id=os.getenv("GOOGLE_OAUTH_CLIENT_ID", ""),
        allowed_google_domains=domains,
        api_bearer_token=os.getenv("API_BEARER_TOKEN", ""),
        sqlite_db_path=Path(os.getenv("SQLITE_DB_PATH", str(data_dir / "omniops.db"))),
        execution_log_path=Path(
            os.getenv("EXECUTION_LOG_PATH", str(logs_dir / "executions.jsonl"))
        ),
        docs_dir=Path(
            os.getenv("DOCS_DIR", str(BASE_DIR / "app" / "knowledge" / "docs"))
        ),
        max_react_iterations=int(os.getenv("MAX_REACT_ITERATIONS", "10")),
        tool_timeout_seconds=float(os.getenv("TOOL_TIMEOUT_SECONDS", "3.0")),
        hitl_refund_threshold_usd=float(
            os.getenv("HITL_REFUND_THRESHOLD_USD", "300.0")
        ),
        enable_response_cache=os.getenv("ENABLE_RESPONSE_CACHE", "true").lower()
        in {"1", "true", "yes"},
        google_cloud_project=os.getenv(
            "GOOGLE_CLOUD_PROJECT", "forus-cl-ti-geminienterprise"
        ),
        vertex_location=os.getenv("VERTEX_LOCATION", "global"),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
        gemini_fallback_model=os.getenv(
            "GEMINI_FALLBACK_MODEL", "gemini-2.5-flash-lite"
        ),
        enable_vertex_llm=os.getenv("ENABLE_VERTEX_LLM", "true").lower()
        in {"1", "true", "yes"},
    )
