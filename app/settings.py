from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = Field(default="local", alias="APP_ENV")
    app_log_level: str = Field(default="INFO", alias="APP_LOG_LEVEL")
    api_port: int = Field(default=8000, alias="API_PORT")

    database_url: str = Field(
        default="postgresql+psycopg://agentops:agentops@localhost:5432/agentops",
        alias="DATABASE_URL",
    )
    redis_url: str = Field(default="redis://localhost:6379/0", alias="REDIS_URL")
    kafka_bootstrap_servers: str = Field(default="localhost:19092", alias="KAFKA_BOOTSTRAP_SERVERS")
    kafka_workflow_topic: str = Field(default="workflow-events", alias="KAFKA_WORKFLOW_TOPIC")
    kafka_dlq_topic: str = Field(default="workflow-events-dlq", alias="KAFKA_DLQ_TOPIC")
    kafka_consumer_group: str = Field(default="agentops-worker", alias="KAFKA_CONSUMER_GROUP")

    workflow_recovery_interval_seconds: int = Field(
        default=10,
        alias="WORKFLOW_RECOVERY_INTERVAL_SECONDS",
    )
    workflow_lock_ttl_seconds: int = Field(default=60, alias="WORKFLOW_LOCK_TTL_SECONDS")

    tool_timeout_seconds: int = Field(default=8, alias="TOOL_TIMEOUT_SECONDS")
    tool_retry_attempts: int = Field(default=3, alias="TOOL_RETRY_ATTEMPTS")
    tool_retry_wait_seconds: int = Field(default=1, alias="TOOL_RETRY_WAIT_SECONDS")

    openai_api_key: str | None = Field(default=None, alias="OPENAI_API_KEY")
    openai_base_url: str = Field(default="https://api.openai.com/v1", alias="OPENAI_BASE_URL")
    openai_model: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL")

    @property
    def uses_real_model(self) -> bool:
        return bool(self.openai_api_key)


@lru_cache
def get_settings() -> Settings:
    # Настройки читаются во многих местах, поэтому один раз собираем их и дальше переиспользуем.
    return Settings()
