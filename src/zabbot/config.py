"""Application settings, loaded from environment / .env file."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Zabbix
    zabbix_url: str
    zabbix_token: str | None = None
    zabbix_user: str | None = None
    zabbix_password: str | None = None

    # HTTP basic auth for the web UI and API
    app_user: str = "admin"
    app_password: str | None = None
    app_secret: str | None = None

    # LLM (OpenAI-compatible providers)
    llm_provider: str = "openrouter"
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_model: str | None = None
    llm_api_key: str | None = None

    def __repr__(self) -> str:
        # Never leak secrets through logs or tracebacks.
        return (
            f"Settings(zabbix_url={self.zabbix_url!r}, "
            f"zabbix_token={'***' if self.zabbix_token else None}, "
            f"llm_provider={self.llm_provider!r})"
        )
