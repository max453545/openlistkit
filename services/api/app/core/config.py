from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


def _find_env_file() -> str | None:
    resolved = Path(__file__).resolve()
    candidates = [Path(".env")]
    for parent in list(resolved.parents)[:5]:
        candidates.append(parent / ".env")
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_find_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database & Redis
    database_url: str = "postgresql+asyncpg://openlistkit:openlistkit@localhost:5432/openlistkit"
    database_url_sync: str = "postgresql://openlistkit:openlistkit@localhost:5432/openlistkit"
    redis_url: str = "redis://localhost:6379/0"

    # Security
    jwt_secret: str = "dev-only-jwt-secret-replace-before-production-use"
    jwt_algorithm: str = "HS256"
    jwt_expire_seconds: int = 86400
    encryption_master_key: str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

    # Bring Your Own LLM
    llm_provider: str = "openai_compatible"
    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str = ""
    llm_model: str = "llama3.2"
    embedding_model: str = ""
    llm_timeout_seconds: float = 8.0

    # URLs & SMTP Defaults
    api_base_url: str = "http://localhost:8000"
    app_base_url: str = "http://localhost:3000"
    mailpit_api_url: str = "http://localhost:8025"
    smtp_default_host: str = "localhost"
    smtp_default_port: int = 1025

    # OAuth2 (optional, dev mock when unconfigured)
    google_client_id: str = ""
    google_client_secret: str = ""
    microsoft_client_id: str = ""
    microsoft_client_secret: str = ""
    oauth_dev_mock: bool = True

    # Optional BYO Waterfall Enrichment API Keys
    apollo_api_key: str = ""
    hunter_api_key: str = ""
    prospeo_api_key: str = ""
    pdl_api_key: str = ""

    # Optional Phase 2 DNS Provider Keys & URLs
    cloudflare_api_token: str = ""
    cloudflare_api_base_url: str = "https://api.cloudflare.com/client/v4"
    porkbun_api_key: str = ""
    porkbun_secret_key: str = ""
    porkbun_api_base_url: str = "https://api.porkbun.com/api/json/v3"
    namecheap_api_key: str = ""
    namecheap_api_base_url: str = "https://api.namecheap.com/xml.response"
    namecheap_api_user: str = ""
    namecheap_client_ip: str = ""
    mailcow_base_url: str = ""
    mailcow_api_key: str = ""
    google_workspace_admin_token: str = ""
    google_workspace_customer_id: str = "my_customer"

    # M7/M8 Deliverability Guardrails, CORS & Optional Crawler Sidecar
    cors_allowed_origins: str = "http://localhost:3000,*"
    bounce_rate_auto_pause_threshold: float = 0.05
    bounce_rate_min_sent_sample: int = 20
    crawler_service_url: str = ""

    # Background Tasks
    background_workers_enabled: bool = True
    campaign_tick_interval_seconds: float = 5.0
    inbound_consumer_block_ms: int = 1000


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
