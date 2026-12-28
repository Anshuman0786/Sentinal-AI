"""Validated application settings.

All configuration comes from environment variables. In production the process
refuses to start with development defaults, so an unedited `.env` cannot be
deployed by accident.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET_MARKERS = ("dev-only", "change-me", "changeme", "example")
DEV_DB_PASSWORDS = ("sentinel_dev_password", "sentinel_pass", "postgres", "password")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    sentinel_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"

    # --- storage / infrastructure
    database_url: str = "postgresql+psycopg://sentinel:sentinel_dev_password@localhost:5432/sentinel"
    db_pool_size: int = 10
    db_max_overflow: int = 10
    redis_url: str = "redis://localhost:6379/0"
    kafka_bootstrap_servers: str = "localhost:9092"
    kafka_topic_prefix: str = "sentinel"  # tests use a separate prefix

    # --- security
    secret_key: str = "dev-only-secret-key-do-not-use-in-production"  # noqa: S105 - rejected at startup in production
    cors_origins: str = "http://localhost:3000,http://localhost:5173"
    session_ttl_hours: int = 24 * 7
    session_idle_minutes: int = 12 * 60
    cookie_secure: bool | None = None  # default: true in production
    password_min_length: int = 10
    email_verification_required: bool = False
    registration_enabled: bool = True
    login_rate_limit: int = 10  # attempts per 5 minutes per ip+email
    api_rate_limit_per_minute: int = 600

    # --- public URLs shown in onboarding instructions and emails
    public_app_url: str = "http://localhost:3000"
    public_ingest_url: str = "http://localhost:4318"
    public_ingest_grpc: str = "localhost:4317"
    # How the API itself reaches the gateway for the connection test (differs from the public URL inside Docker).
    ingest_internal_url: str = ""

    # --- email
    smtp_host: str = ""
    smtp_port: int = 1025
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = False
    email_from: str = "SentinelAI <no-reply@sentinel.local>"

    # --- ingestion limits
    ingest_http_port: int = 4318
    ingest_grpc_port: int = 4317
    ingest_max_body_bytes: int = 4 * 1024 * 1024
    ingest_max_decompressed_bytes: int = 16 * 1024 * 1024
    ingest_rate_limit_per_second: int = 200  # requests per key
    ingest_key_cache_seconds: int = 30
    max_attribute_count: int = 48
    max_attribute_value_length: int = 512
    max_log_body_length: int = 8192
    max_ingest_lag_hours: int = 48
    max_future_skew_seconds: int = 300

    # --- pipeline
    agg_bucket_seconds: int = 60
    pipeline_tick_seconds: float = 5.0
    rollup_lookback_buckets: int = 4
    baseline_buckets: int = 120
    min_baseline_buckets: int = 20
    anomaly_persistence_buckets: int = 2
    anomaly_cooldown_buckets: int = 4
    correlation_window_seconds: int = 600
    incident_quiet_resolve_seconds: int = 900
    incident_reopen_window_seconds: int = 1800
    iforest_min_samples: int = 120
    iforest_retrain_minutes: int = 60
    writer_batch_size: int = 200

    # --- retrieval / embeddings
    embedding_provider: Literal["fastembed", "hash"] = "fastembed"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dim: int = 384

    # --- investigation / LLM
    llm_provider: Literal["none", "anthropic", "openai_compatible"] = "none"
    llm_model: str = ""
    llm_base_url: str = ""
    llm_api_key: str = ""
    anthropic_api_key: str = ""
    llm_timeout_seconds: float = 45.0
    llm_max_retries: int = 2
    llm_max_output_tokens: int = 4000
    llm_max_evidence_items: int = 40

    # --- operations
    model_dir: str = "./var/models"
    plans_file: str = ""
    allow_fault_injection: bool = False
    metrics_port: int = 0  # worker Prometheus exporter; 0 disables
    max_retention_days: int = 90

    webhook_allow_private_networks: bool = Field(
        default=False,
        description="Permit outbound webhooks to private/loopback addresses (development only).",
    )

    @property
    def is_production(self) -> bool:
        return self.sentinel_env == "production"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def cookies_secure(self) -> bool:
        return self.is_production if self.cookie_secure is None else self.cookie_secure

    @model_validator(mode="after")
    def _refuse_insecure_production(self) -> "Settings":
        if not self.is_production:
            return self
        problems: list[str] = []
        if len(self.secret_key) < 32 or any(m in self.secret_key.lower() for m in DEV_SECRET_MARKERS):
            problems.append("SECRET_KEY must be a unique random value of at least 32 characters")
        if any(f":{p}@" in self.database_url for p in DEV_DB_PASSWORDS):
            problems.append("DATABASE_URL uses a development password")
        if "*" in self.cors_origin_list or any("localhost" in o for o in self.cors_origin_list):
            problems.append("CORS_ORIGINS must list the production origin(s) only")
        if not self.public_app_url.startswith("https://"):
            problems.append("PUBLIC_APP_URL must be https in production")
        if self.cookie_secure is False:
            problems.append("COOKIE_SECURE cannot be false in production")
        if self.allow_fault_injection:
            problems.append("ALLOW_FAULT_INJECTION must be false in production")
        if self.webhook_allow_private_networks:
            problems.append("WEBHOOK_ALLOW_PRIVATE_NETWORKS must be false in production")
        if problems:
            raise ValueError("Unsafe production configuration: " + "; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
