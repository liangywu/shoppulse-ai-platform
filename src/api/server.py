from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from config.settings import get_settings
from src.agents.orchestrator import MultiAgentOrchestrator, ResumeError
from src.harness.state_store import SQLiteStateStore
from src.mcp_servers.ecommerce_ops_server import OrderStore
from src.mcp_servers.mcp_client import MCPClientManager
from src.monitoring.telemetry import TelemetryManager

STATIC_DIR = Path(__file__).resolve().parent / "static"


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    # 只接受 order_support_vN 格式，避免用檔名讀到 skills/ 以外的檔案
    skill_version: str = Field(default="order_support_v2", pattern=r"^order_support_v\d+$")
    approval_token: Optional[str] = None
    max_steps: Optional[int] = Field(default=None, ge=1, le=20)


class ResumeRequest(BaseModel):
    approval_token: Optional[str] = None
    max_steps: Optional[int] = Field(default=None, ge=1, le=20)


state: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    mcp_manager = MCPClientManager()
    state_store = SQLiteStateStore(settings.state_db_path)
    telemetry = TelemetryManager(settings)
    orchestrator = MultiAgentOrchestrator(settings, mcp_manager, state_store, telemetry)
    state["settings"] = settings
    state["mcp"] = mcp_manager
    state["store"] = state_store
    state["telemetry"] = telemetry
    state["orchestrator"] = orchestrator
    try:
        yield
    finally:
        mcp_manager.close()


app = FastAPI(title="ShopPulse Enterprise AI Agent Platform", lifespan=lifespan)


@app.get("/", response_class=HTMLResponse)
def index():
    html_file = STATIC_DIR / "index.html"
    return HTMLResponse(html_file.read_text(encoding="utf-8"))


@app.get("/livez")
def livez():
    """存活檢查（給 Docker / K8s probe）：只確認 API 本身活著，不打模型。"""
    return {"status": "alive"}


@app.get("/health")
def health():
    s = state["settings"]
    tel: TelemetryManager = state["telemetry"]
    if not s.langfuse_ready:
        langfuse = "未設定金鑰（不送追蹤）"
    elif tel.langfuse_last_error:
        langfuse = f"送出失敗：{tel.langfuse_last_error}"
    else:
        langfuse = "已啟用"
    return {
        "status": "ok",
        "llm": state["orchestrator"].llm.ping(),
        "embed_model": s.embed_model,
        "mcp_servers": list(state["mcp"].servers.keys()),
        "registered_tools": [t["name"] for t in state["mcp"].all_tools],
        "langfuse": langfuse,
    }


@app.post("/api/reset-demo")
def reset_demo():
    """重置示範訂單回初始狀態（demo 前按一次，避免訂單已被先前測試退款）。"""
    return OrderStore(state["settings"].ecommerce_db_path).reset_demo()


@app.post("/api/chat")
def chat(req: ChatRequest):
    orch: MultiAgentOrchestrator = state["orchestrator"]
    res = orch.handle_request(
        user_message=req.message,
        support_skill_name=req.skill_version,
        approval_token=req.approval_token,
        max_steps_override=req.max_steps,
    )
    return res.model_dump()


@app.post("/api/sessions/{session_id}/resume")
def resume(session_id: str, req: ResumeRequest):
    """從存檔點續跑：主管填入核准碼後接續被攔下的退款，或提高步數上限後繼續。"""
    orch: MultiAgentOrchestrator = state["orchestrator"]
    try:
        res = orch.resume_session(session_id, approval_token=req.approval_token, max_steps_override=req.max_steps)
    except ResumeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return res.model_dump()


@app.get("/api/sessions")
def list_sessions():
    return {"sessions": state["store"].list_recent_sessions(limit=20)}


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str):
    data = state["store"].get_session_history(session_id)
    if not data:
        raise HTTPException(status_code=404, detail="Session not found")
    return data


@app.get("/api/audit")
def list_audit():
    return {"audit_logs": state["store"].list_audit_logs(limit=50)}


@app.get("/metrics")
def metrics():
    payload, content_type = state["telemetry"].render_prometheus_metrics()
    return Response(content=payload, media_type=content_type)
