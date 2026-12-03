import base64
import json
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any, Dict
from config.settings import Settings

try:
    from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
    PROM_AVAILABLE = True
except ImportError:
    PROM_AVAILABLE = False


class TelemetryManager:
    _metrics_initialized = False
    _req_counter = None
    _tool_counter = None
    _gov_counter = None
    _cost_counter = None
    _latency_hist = None

    def __init__(self, settings: Settings):
        self.settings = settings
        self.local_counters: Dict[str, Any] = {
            "requests": 0,
            "tools": {},
            "governance": {},
            "cost_usd": 0.0,
        }
        if PROM_AVAILABLE and not TelemetryManager._metrics_initialized:
            TelemetryManager._req_counter = Counter(
                "shoppulse_requests_total", "Total customer support requests", ["status", "skill"]
            )
            TelemetryManager._tool_counter = Counter(
                "shoppulse_mcp_tool_calls_total", "Total MCP tool invocations", ["tool_name"]
            )
            TelemetryManager._gov_counter = Counter(
                "shoppulse_governance_events_total", "Total harness governance interventions", ["decision"]
            )
            TelemetryManager._cost_counter = Counter(
                "shoppulse_llm_cost_usd_total", "Cumulative LLM cost in USD"
            )
            TelemetryManager._latency_hist = Histogram(
                "shoppulse_request_latency_seconds", "End-to-end orchestration latency in seconds"
            )
            TelemetryManager._metrics_initialized = True

    def record_request(self, status: str, skill: str, latency_sec: float, cost_usd: float) -> None:
        self.local_counters["requests"] += 1
        self.local_counters["cost_usd"] = round(self.local_counters["cost_usd"] + cost_usd, 6)
        if PROM_AVAILABLE and TelemetryManager._req_counter is not None:
            TelemetryManager._req_counter.labels(status=status, skill=skill).inc()
            TelemetryManager._latency_hist.observe(latency_sec)
            TelemetryManager._cost_counter.inc(cost_usd)

    def record_tool_call(self, tool_name: str) -> None:
        self.local_counters["tools"][tool_name] = self.local_counters["tools"].get(tool_name, 0) + 1
        if PROM_AVAILABLE and TelemetryManager._tool_counter is not None:
            TelemetryManager._tool_counter.labels(tool_name=tool_name).inc()

    def record_governance_event(self, decision: str) -> None:
        self.local_counters["governance"][decision] = self.local_counters["governance"].get(decision, 0) + 1
        if PROM_AVAILABLE and TelemetryManager._gov_counter is not None:
            TelemetryManager._gov_counter.labels(decision=decision).inc()

    def emit_langfuse_trace(
        self,
        session_id: str,
        user_message: str,
        final_answer: str,
        metadata: Dict[str, Any],
    ) -> bool:
        if not self.settings.langfuse_enabled:
            return False
        now = datetime.now(timezone.utc).isoformat()
        payload = {
            "batch": [
                {
                    "id": str(uuid.uuid4()),
                    "type": "trace-create",
                    "timestamp": now,
                    "body": {
                        "id": session_id,
                        "name": "shoppulse-multi-agent-support",
                        "sessionId": session_id,
                        "input": {"message": user_message},
                        "output": {"answer": final_answer},
                        "metadata": metadata,
                    },
                }
            ]
        }
        auth = base64.b64encode(
            f"{self.settings.langfuse_public_key}:{self.settings.langfuse_secret_key}".encode("utf-8")
        ).decode("ascii")
        req = urllib.request.Request(
            f"{self.settings.langfuse_host}/api/public/ingestion",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Basic {auth}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                return 200 <= resp.status < 300
        except Exception:
            return False

    def render_prometheus_metrics(self) -> tuple[bytes, str]:
        if PROM_AVAILABLE:
            return generate_latest(), CONTENT_TYPE_LATEST
        lines = [
            f"shoppulse_requests_total {self.local_counters['requests']}",
            f"shoppulse_llm_cost_usd_total {self.local_counters['cost_usd']}",
        ]
        return ("\n".join(lines) + "\n").encode("utf-8"), "text/plain"
