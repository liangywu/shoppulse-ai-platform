import os
from pathlib import Path
from pydantic import BaseModel

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseModel):
    app_name: str = "ShopPulse Enterprise AI Agent Platform"
    openai_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"

    max_agent_steps: int = 6
    max_session_cost_usd: float = 0.05
    refund_approval_threshold_twd: float = 1000.0

    active_support_skill: str = "order_support_v2"

    langfuse_enabled: bool = True
    langfuse_host: str = "http://localhost:3000"
    langfuse_public_key: str = "pk-lf-shoppulse-demo"
    langfuse_secret_key: str = "sk-lf-shoppulse-demo"

    state_db_path: str = str(BASE_DIR / "data" / "agent_state.db")
    ecommerce_db_path: str = str(BASE_DIR / "data" / "ecommerce.db")
    vector_store_dir: str = str(BASE_DIR / "data" / "vector_db")

    @property
    def is_live_llm(self) -> bool:
        return bool(self.openai_api_key)


def get_settings() -> Settings:
    return Settings(
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
        llm_model=os.getenv("LLM_MODEL", "gpt-4o-mini"),
        max_agent_steps=int(os.getenv("MAX_AGENT_STEPS", "6")),
        max_session_cost_usd=float(os.getenv("MAX_SESSION_COST_USD", "0.05")),
        refund_approval_threshold_twd=float(os.getenv("REFUND_APPROVAL_THRESHOLD_TWD", "1000")),
        active_support_skill=os.getenv("ACTIVE_SUPPORT_SKILL", "order_support_v2"),
        langfuse_enabled=os.getenv("LANGFUSE_ENABLED", "true").lower() == "true",
        langfuse_host=os.getenv("LANGFUSE_HOST", "http://localhost:3000").rstrip("/"),
        langfuse_public_key=os.getenv("LANGFUSE_PUBLIC_KEY", "pk-lf-shoppulse-demo"),
        langfuse_secret_key=os.getenv("LANGFUSE_SECRET_KEY", "sk-lf-shoppulse-demo"),
        state_db_path=os.getenv("STATE_DB_PATH", str(BASE_DIR / "data" / "agent_state.db")),
        ecommerce_db_path=os.getenv("ECOMMERCE_DB_PATH", str(BASE_DIR / "data" / "ecommerce.db")),
        vector_store_dir=os.getenv("VECTOR_STORE_DIR", str(BASE_DIR / "data" / "vector_db")),
    )
