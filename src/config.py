import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()


def _first_env(*names: str, default: str = "") -> str:
    for name in names:
        val = os.getenv(name, "").strip().strip('"').strip("'")
        if val and not val.lower().startswith("your_"):
            return val
    return default


class Settings:
    # Meta WhatsApp Cloud API
    @property
    def META_VERIFY_TOKEN(self) -> str:
        return _first_env("META_VERIFY_TOKEN", default="cxcoast_verify_2026")

    @property
    def META_APP_SECRET(self) -> str:
        return _first_env("META_APP_SECRET")

    @property
    def META_ACCESS_TOKEN(self) -> str:
        return _first_env("META_ACCESS_TOKEN")

    @property
    def META_PHONE_NUMBER_ID(self) -> str:
        return _first_env("META_PHONE_NUMBER_ID")

    @property
    def META_WABA_ID(self) -> str:
        return _first_env("META_WABA_ID")

    @property
    def META_GRAPH_VERSION(self) -> str:
        return _first_env("META_GRAPH_VERSION", default="v21.0")

    # App & Database
    @property
    def DATABASE_PATH(self) -> Path:
        return Path(_first_env("DATABASE_PATH", default="data/cxcoast.db"))

    # LLM (OpenAI-compatible: Groq Cloud, OpenAI, or local FreeLLMAPI router)
    @property
    def LLM_BASE_URL(self) -> str:
        explicit = _first_env("FREELM_BASE_URL", "LLM_BASE_URL", "OPENAI_BASE_URL")
        if explicit:
            return explicit.rstrip("/")
        if _first_env("GROQ_API_KEY"):
            return "https://api.groq.com/openai/v1"
        if _first_env("OPENAI_API_KEY"):
            return "https://api.openai.com/v1"
        return "https://api.groq.com/openai/v1"

    @property
    def LLM_API_KEY(self) -> str:
        return _first_env("FREELM_API_KEY", "LLM_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY")

    @property
    def LLM_MODEL(self) -> str:
        explicit = _first_env("FREELM_DEFAULT_MODEL", "LLM_MODEL", "GROQ_MODEL", "OPENAI_MODEL")
        if explicit:
            return explicit
        if _first_env("GROQ_API_KEY"):
            return "llama-3.3-70b-versatile"
        if _first_env("OPENAI_API_KEY"):
            return "gpt-4o-mini"
        return "llama-3.3-70b-versatile"

    @property
    def LLM_FALLBACK_MODELS(self) -> list[str]:
        raw = _first_env("FREELM_FALLBACK_MODELS", "LLM_FALLBACK_MODELS")
        return [m.strip() for m in raw.split(",") if m.strip()]

    @property
    def LLM_TIMEOUT_SECONDS(self) -> float:
        return float(_first_env("LLM_TIMEOUT_SECONDS", default="25"))

    # Policy & Security
    @property
    def POLICY_PATH(self) -> Path:
        return Path(_first_env("POLICY_PATH", default="config/policy.yaml"))

    @property
    def SAMPLE_ORDERS_PATH(self) -> Path:
        return Path(_first_env("SAMPLE_ORDERS_PATH", default="config/sample_orders.json"))

    @property
    def PHONE_ENCRYPTION_KEY(self) -> str:
        return _first_env("PHONE_ENCRYPTION_KEY")


settings = Settings()
