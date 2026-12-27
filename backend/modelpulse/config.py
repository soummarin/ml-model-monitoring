"""Environment-based configuration. Every variable is prefixed ``MODELPULSE_``."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MODELPULSE_", env_file=".env", extra="ignore")

    # There is deliberately no default secret: the process refuses to start without one.
    secret_key: str = Field(min_length=32)
    database_url: str = "postgresql+psycopg://modelpulse:modelpulse@localhost:5432/modelpulse"
    storage_dir: Path = Path("./var/storage")

    access_token_minutes: int = 60
    cors_origins: str = "http://localhost:5173"
    log_level: str = "INFO"
    log_json: bool = True

    max_upload_mb: int = 50
    max_artifact_mb: int = 100
    max_csv_rows: int = 500_000
    max_csv_columns: int = 500

    redis_url: str | None = None
    login_attempts_per_minute: int = 10
    requests_per_minute: int = 1200

    kafka_bootstrap_servers: str | None = None
    kafka_topic: str = "modelpulse.predictions"
    kafka_dlq_topic: str = "modelpulse.predictions.dlq"
    kafka_group_id: str = "modelpulse-ingestion"

    worker_poll_seconds: float = 2.0
    worker_sweep_seconds: float = 60.0
    run_timeout_minutes: int = 15
    max_run_predictions: int = 50_000
    max_stored_anomalies: int = 500

    bootstrap_admin_email: str | None = None
    bootstrap_admin_password: str | None = None

    @field_validator("redis_url", "kafka_bootstrap_servers", mode="before")
    @classmethod
    def _blank_is_none(cls, v: str | None) -> str | None:
        return v or None

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
