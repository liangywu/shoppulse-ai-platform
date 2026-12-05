"""可觀測性：Prometheus 指標（給 Grafana）＋ Langfuse 追蹤（每次對話一條 trace，底下每次模型呼叫與工具呼叫都有紀錄）。"""

from __future__ import annotations

import base64
import json
import logging
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

from config.settings import Settings

log = logging.getLogger("shoppulse.telemetry")

REQUESTS = Counter("shoppulse_requests_total", "Customer support requests", ["status", "skill"])
TOOL_CALLS = Counter("shoppulse_mcp_tool_calls_total", "MCP tool invocations", ["tool_name"])
GOVERNANCE = Counter("shoppulse_governance_events_total", "Harness governance interventions", ["decision"])
COST = Counter("shoppulse_llm_cost_usd_total", "Estimated LLM cost in USD")
TOKENS = Counter("shoppulse_llm_tokens_total", "LLM tokens reported by the model API", ["kind"])
LLM_ERRORS = Counter("shoppulse_llm_errors_total", "Failed LLM calls")
REQUEST_LATENCY = Histogram(
    "shoppulse_request_latency_seconds", "End-to-end orchestration latency",
    buckets=(1, 2.5, 5, 10, 20, 40, 80, 160, 320),
)
LLM_LATENCY = Histogram(
    "shoppulse_llm_call_latency_seconds", "Latency of one LLM call",
    buckets=(0.5, 1, 2, 4, 8, 16, 32, 64, 128),
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class TraceRecorder:
    """收集一次對話的 Langfuse 事件，結束時一次送出。"""

    def __init__(self, trace_id: str, name: str, user_input: str, session_id: str):
        self.trace_id = trace_id
        self.events: List[Dict[str, Any]] = []
        self._event("trace-create", {
            "id": trace_id, "name": name, "sessionId": session_id,
            "input": {"message": user_input}, "timestamp": _now().isoformat(),
        })

    def _event(self, type_: str, body: Dict[str, Any]) -> None:
        self.events.append({"id": str(uuid.uuid4()), "type": type_, "timestamp": _now().isoformat(), "body": body})

    def _times(self, latency_ms: float) -> tuple[str, str]:
        end = _now()
        return (end - timedelta(milliseconds=latency_ms)).isoformat(), end.isoformat()

    def generation(self, name: str, model: str, input: Any, output: Any,
                   prompt_tokens: int, completion_tokens: int, latency_ms: float) -> None:
        start, end = self._times(latency_ms)
        self._event("generation-create", {
            "id": str(uuid.uuid4()), "traceId": self.trace_id, "name": name, "model": model,
            "input": input, "output": output, "startTime": start, "endTime": end,
            "usage": {"input": prompt_tokens, "output": completion_tokens, "unit": "TOKENS"},
        })

    def span(self, name: str, input: Any, output: Any, metadata: Dict[str, Any], latency_ms: float) -> None:
        start, end = self._times(latency_ms)
        self._event("span-create", {
            "id": str(uuid.uuid4()), "traceId": self.trace_id, "name": name,
            "input": input, "output": output, "metadata": metadata, "startTime": start, "endTime": end,
        })

    def finish(self, output: Any, metadata: Dict[str, Any]) -> None:
        self._event("trace-create", {"id": self.trace_id, "output": output, "metadata": metadata})


class TelemetryManager:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.langfuse_last_error: str | None = None
        if settings.langfuse_enabled and not settings.langfuse_ready:
            log.warning("LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY 沒有設定：不送 Langfuse 追蹤")

    # ---------- Prometheus ----------
    def record_request(self, status: str, skill: str, latency_sec: float, cost_usd: float) -> None:
        REQUESTS.labels(status=status, skill=skill).inc()
        REQUEST_LATENCY.observe(latency_sec)
        COST.inc(cost_usd)

    def record_llm_call(self, prompt_tokens: int, completion_tokens: int, latency_sec: float) -> None:
        TOKENS.labels(kind="prompt").inc(prompt_tokens)
        TOKENS.labels(kind="completion").inc(completion_tokens)
        LLM_LATENCY.observe(latency_sec)

    def record_llm_error(self) -> None:
        LLM_ERRORS.inc()

    def record_tool_call(self, tool_name: str) -> None:
        TOOL_CALLS.labels(tool_name=tool_name).inc()

    def record_governance_event(self, decision: str) -> None:
        GOVERNANCE.labels(decision=decision).inc()

    def render_prometheus_metrics(self) -> tuple[bytes, str]:
        return generate_latest(), CONTENT_TYPE_LATEST

    # ---------- Langfuse ----------
    def new_trace(self, session_id: str, user_message: str) -> TraceRecorder | None:
        if not self.settings.langfuse_ready:
            return None
        return TraceRecorder(str(uuid.uuid4()), "shoppulse-multi-agent-support", user_message, session_id)

    def flush_trace(self, trace: TraceRecorder | None) -> bool:
        """送出 Langfuse 事件；失敗會記錄在 log 與 /health，不會假裝成功。"""
        if trace is None:
            return False
        auth = base64.b64encode(
            f"{self.settings.langfuse_public_key}:{self.settings.langfuse_secret_key}".encode()
        ).decode()
        req = urllib.request.Request(
            f"{self.settings.langfuse_host}/api/public/ingestion",
            data=json.dumps({"batch": trace.events}, ensure_ascii=False, default=str).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Basic {auth}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                body = json.loads(resp.read() or b"{}")
            errors = body.get("errors") or []
            if errors:
                self.langfuse_last_error = json.dumps(errors[:2], ensure_ascii=False)
                log.warning("Langfuse 拒收部分事件：%s", self.langfuse_last_error)
                return False
            self.langfuse_last_error = None
            return True
        except Exception as exc:
            self.langfuse_last_error = f"{type(exc).__name__}: {exc}"
            log.warning("Langfuse 送出失敗：%s", self.langfuse_last_error)
            return False
