"""Application settings. Every secret comes from the environment / .env file."""
from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    env: str = Field(default="dev", description="dev | staging | prod")
    log_level: str = "INFO"

    # Comma-separated exact frontend origins allowed by CORS in non-dev envs,
    # e.g. "https://meridian.vercel.app,https://www.example.com". In dev, all
    # origins are allowed. In prod this MUST be set or the browser blocks the
    # frontend. Set via the CORS_ORIGINS environment variable on the host.
    cors_origins: str = ""

    # Dev default is a local SQLite file so the API runs without Docker/Postgres.
    # Production (docker-compose) overrides with postgresql+asyncpg://...
    database_url: str = "sqlite+aiosqlite:///./equity_research.db"
    # 'memory://' selects the in-process control plane (no Redis needed in dev).
    redis_url: str = "memory://"

    @field_validator("database_url")
    @classmethod
    def _normalize_database_url(cls, v: str) -> str:
        """Managed Postgres hosts (Vercel Postgres, Neon, Supabase, Railway,
        Render) hand out plain postgres:// / postgresql:// URLs with a
        psycopg-style ?sslmode=require query param. Rewrite to the asyncpg
        driver and drop sslmode, which asyncpg's DBAPI doesn't understand —
        TLS is negotiated separately in database.py's connect_args."""
        if v.startswith("postgres://"):
            v = "postgresql://" + v[len("postgres://"):]
        if v.startswith("postgresql://"):
            v = "postgresql+asyncpg://" + v[len("postgresql://"):]
        if v.startswith("postgresql+asyncpg://"):
            parts = urlsplit(v)
            query = dict(parse_qsl(parts.query))
            query.pop("sslmode", None)
            query.pop("channel_binding", None)
            v = urlunsplit(parts._replace(query=urlencode(query)))
        return v

    # Comma-separated API keys the frontend may present via X-API-Key.
    # Empty ⇒ auth disabled (dev only; startup logs a warning outside dev).
    api_keys: str = ""

    # LLM gateway (AI pipeline, phase 8) — supports Gemini, Groq, OpenRouter,
    # or any OpenAI-compatible /chat/completions endpoint.
    gemini_api_key: str = ""
    groq_api_key: str = ""
    openrouter_api_key: str = ""
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model_analysis: str = "anthropic/claude-sonnet-4.5"
    llm_model_classify: str = "anthropic/claude-haiku-4.5"
    llm_fallback_models: str | None = None

    # Data providers — adapters register only when their key is present.
    alpha_vantage_api_key: str = ""
    fmp_api_key: str = ""
    finnhub_api_key: str = ""
    polygon_api_key: str = ""
    fred_api_key: str = ""
    newsapi_api_key: str = ""
    sec_edgar_user_agent: str = "EquityResearchPlatform contact@example.com"

    http_connect_timeout: float = 5.0
    http_read_timeout: float = 15.0

    circuit_failure_threshold: int = 5
    circuit_cooldown_seconds: int = 300

    @property
    def api_key_list(self) -> list[str]:
        return [k.strip() for k in self.api_keys.split(",") if k.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def resolved_llm_base_url(self) -> str:
        if self.llm_base_url:
            return self.llm_base_url
        if not self.llm_api_key:
            if self.gemini_api_key:
                return "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
            if self.groq_api_key:
                return "https://api.groq.com/openai/v1/chat/completions"
        return "https://openrouter.ai/api/v1/chat/completions"

    @property
    def resolved_llm_api_key(self) -> str:
        if self.llm_api_key:
            return self.llm_api_key
        url = self.resolved_llm_base_url
        if self.gemini_api_key and "generativelanguage.googleapis.com" in url:
            return self.gemini_api_key
        if self.groq_api_key and "api.groq.com" in url:
            return self.groq_api_key
        return self.openrouter_api_key

    @staticmethod
    def _is_openrouter_model(model: str) -> bool:
        return (
            model.startswith("anthropic/")
            or model.endswith(":free")
            or model == "openrouter/free"
        )

    @property
    def resolved_llm_model_analysis(self) -> str:
        url = self.resolved_llm_base_url
        if "generativelanguage.googleapis.com" in url and self._is_openrouter_model(
            self.llm_model_analysis
        ):
            return "gemini-3.1-flash-lite"
        if "api.groq.com" in url and self._is_openrouter_model(self.llm_model_analysis):
            return "llama-3.3-70b-versatile"
        return self.llm_model_analysis

    @property
    def resolved_llm_model_classify(self) -> str:
        url = self.resolved_llm_base_url
        if "generativelanguage.googleapis.com" in url and self._is_openrouter_model(
            self.llm_model_classify
        ):
            return "gemini-3.1-flash-lite"
        if "api.groq.com" in url and self._is_openrouter_model(self.llm_model_classify):
            return "llama-3.1-8b-instant"
        return self.llm_model_classify

    @property
    def llm_fallback_model_list(self) -> list[str]:
        if self.llm_fallback_models is not None:
            return [m.strip() for m in self.llm_fallback_models.split(",") if m.strip()]
        url = self.resolved_llm_base_url
        if "generativelanguage.googleapis.com" in url:
            return [
                "gemini-3.1-flash-lite",
                "gemini-flash-lite-latest",
                "gemini-3-flash-preview",
            ]
        if "api.groq.com" in url:
            return ["llama-3.1-8b-instant"]
        if "openrouter.ai" in url:
            return [
                "nvidia/nemotron-3-ultra-550b-a55b:free",
                "nvidia/nemotron-3.5-super-vl:free",
                "meta/muse-ember-1.1:free",
                "nvidia/nemotron-3.5-lightning:free",
                "openrouter/free",
            ]
        return []


@lru_cache
def get_settings() -> Settings:
    return Settings()
