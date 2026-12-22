"""集中管理設定：一律從環境變數（.env）讀取，程式裡不放任何金鑰。"""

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

    # 對話模型：任何 OpenAI 相容端點。預設是本機 Ollama（第 6 週 llm.py 的做法）
    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str = "ollama"  # Ollama 不驗證金鑰；雲端供應商才需要真的金鑰
    llm_model: str = "qwen3:4b"  # 預設改小模型：8b 在一般筆電 CPU 太慢（見 docs/DEMO.md）；評估數字是在 8b 取得
    llm_timeout_sec: float = 180.0
    llm_disable_thinking: bool = True  # qwen3 關閉思考模式（見 src/llm/client.py）
    llm_max_tokens: int = 320  # 每次輸出上限：工具呼叫與簡短回覆足夠，避免 CPU 上無上限生成
    llm_router_max_tokens: int = 96  # 路由 JSON 上限

    # Embedding 模型（RAG 用），預設同一個 Ollama
    embed_base_url: str = "http://localhost:11434/v1"
    embed_api_key: str = "ollama"
    embed_model: str = "bge-m3"

    # 成本估算單價（美元 / 每百萬 token）。本地模型實際花費是 0，
    # 這裡用「同樣 token 數改用雲端輕量模型」的單價估算，讓成本上限有意義。
    price_input_per_1m: float = 0.15
    price_output_per_1m: float = 0.60

    # Harness 安全上限
    max_agent_steps: int = 8
    max_session_cost_usd: float = 0.05
    refund_approval_threshold_twd: float = 1000.0
    max_tool_output_chars: int = 1500

    active_support_skill: str = "order_support_v2"

    # Langfuse：金鑰沒設定就不送（不會假裝送成功）
    langfuse_enabled: bool = True
    langfuse_host: str = "http://localhost:3000"
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""

    state_db_path: str = str(BASE_DIR / "data" / "agent_state.db")
    ecommerce_db_path: str = str(BASE_DIR / "data" / "ecommerce.db")
    # Qdrant：http://… 連伺服器、path:… 用本機檔案模式、:memory: 用記憶體
    qdrant_url: str = "path:" + str(BASE_DIR / "data" / "qdrant")

    @property
    def langfuse_ready(self) -> bool:
        return self.langfuse_enabled and bool(self.langfuse_public_key and self.langfuse_secret_key)


def _env(name: str, default: str) -> str:
    return os.getenv(name, default).strip()


def get_settings() -> Settings:
    d = Settings()
    llm_base = _env("LLM_BASE_URL", d.llm_base_url).rstrip("/")
    return Settings(
        llm_base_url=llm_base,
        llm_api_key=_env("LLM_API_KEY", d.llm_api_key) or "ollama",
        llm_model=_env("LLM_MODEL", d.llm_model),
        llm_timeout_sec=float(_env("LLM_TIMEOUT_SEC", str(d.llm_timeout_sec))),
        llm_disable_thinking=_env("LLM_DISABLE_THINKING", "true").lower() == "true",
        llm_max_tokens=int(_env("LLM_MAX_TOKENS", str(d.llm_max_tokens))),
        llm_router_max_tokens=int(_env("LLM_ROUTER_MAX_TOKENS", str(d.llm_router_max_tokens))),
        embed_base_url=_env("EMBED_BASE_URL", llm_base).rstrip("/"),
        embed_api_key=_env("EMBED_API_KEY", _env("LLM_API_KEY", d.embed_api_key)) or "ollama",
        embed_model=_env("EMBED_MODEL", d.embed_model),
        price_input_per_1m=float(_env("PRICE_INPUT_PER_1M", str(d.price_input_per_1m))),
        price_output_per_1m=float(_env("PRICE_OUTPUT_PER_1M", str(d.price_output_per_1m))),
        max_agent_steps=int(_env("MAX_AGENT_STEPS", str(d.max_agent_steps))),
        max_session_cost_usd=float(_env("MAX_SESSION_COST_USD", str(d.max_session_cost_usd))),
        refund_approval_threshold_twd=float(_env("REFUND_APPROVAL_THRESHOLD_TWD", str(d.refund_approval_threshold_twd))),
        max_tool_output_chars=int(_env("MAX_TOOL_OUTPUT_CHARS", str(d.max_tool_output_chars))),
        active_support_skill=_env("ACTIVE_SUPPORT_SKILL", d.active_support_skill),
        langfuse_enabled=_env("LANGFUSE_ENABLED", "true").lower() == "true",
        langfuse_host=_env("LANGFUSE_HOST", d.langfuse_host).rstrip("/"),
        langfuse_public_key=_env("LANGFUSE_PUBLIC_KEY", ""),
        langfuse_secret_key=_env("LANGFUSE_SECRET_KEY", ""),
        state_db_path=_env("STATE_DB_PATH", d.state_db_path),
        ecommerce_db_path=_env("ECOMMERCE_DB_PATH", d.ecommerce_db_path),
        qdrant_url=_env("QDRANT_URL", d.qdrant_url),
    )
