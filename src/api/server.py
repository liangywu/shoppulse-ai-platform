from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from config.settings import get_settings
from src.agents.orchestrator import MultiAgentOrchestrator
from src.harness.state_store import SQLiteStateStore
from src.mcp_servers.mcp_client import MCPClientManager
from src.monitoring.telemetry import TelemetryManager

STATIC_DIR = Path(__file__).resolve().parent / "static"


class ChatRequest(BaseModel):
    message: str
    skill_version: str = "order_support_v2"
    approval_token: Optional[str] = None
    max_steps: Optional[int] = None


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


@app.get("/health")
def health():
    s = state["settings"]
    return {
        "status": "ok",
        "mode": "live_llm" if s.is_live_llm else "offline_demo_engine",
        "mcp_servers": list(state["mcp"].servers.keys()),
        "registered_tools": [t["name"] for t in state["mcp"].all_tools],
    }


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
