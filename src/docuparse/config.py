from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://postgres:postgres@localhost:5434/docuparse"
    rabbitmq_url: str = "amqp://guest:guest@localhost:5673/"
    claude_model: str = "claude-opus-5-6"
    max_output_tokens: int = 8000

    queue_name: str = "documents.extract"
    max_attempts: int = 3
    retry_delay_ms: int = 10_000

    # Below this score (or with any validation issue) a result is flagged for human review.
    review_threshold: float = 0.8
    max_upload_bytes: int = 10 * 1024 * 1024


settings = Settings()

# USD per million tokens for claude-opus-5-6.
PRICING_PER_MTOK = {"input": 4.0, "output": 20.0, "cache_write": 5.0, "cache_read": 0.2}
