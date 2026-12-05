import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
PROTOCOL_VERSION = "2025-06-18"


class StdioMCPConnection:
    """啟動 MCP server 子程序，用 MCP 協定（JSON-RPC 2.0 over stdio）溝通：initialize → tools/list → tools/call。"""

    def __init__(self, name: str, module_path: str, env_overrides: Dict[str, str] | None = None):
        self.name = name
        self.module_path = module_path
        self._req_id = 0
        env = os.environ.copy()
        env["PYTHONPATH"] = str(PROJECT_ROOT)
        if env_overrides:
            env.update(env_overrides)
        self.proc = subprocess.Popen(
            [sys.executable, "-m", module_path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self._initialize()

    def _send(self, method: str, params: Dict[str, Any] | None = None, notify: bool = False) -> Dict[str, Any]:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        if not notify:
            self._req_id += 1
            payload["id"] = self._req_id
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        if notify:
            return {}
        while True:  # 略過 server 主動送來的通知（沒有 id 或 id 不符）
            line = self.proc.stdout.readline()
            if not line:
                err = self.proc.stderr.read() if self.proc.stderr else ""
                raise RuntimeError(f"MCP server {self.name} closed unexpectedly: {err[-2000:]}")
            resp = json.loads(line)
            if resp.get("id") == self._req_id:
                break
        if "error" in resp:
            raise RuntimeError(f"MCP error from {self.name}: {resp['error']}")
        return resp.get("result", {})

    def _initialize(self) -> None:
        result = self._send("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "shoppulse-harness", "version": "2.0.0"},
        })
        self.server_info = result.get("serverInfo", {})
        self._send("notifications/initialized", notify=True)

    def list_tools(self) -> List[Dict[str, Any]]:
        return self._send("tools/list").get("tools", [])

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        res = self._send("tools/call", {"name": tool_name, "arguments": arguments})
        text = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
        if res.get("isError"):  # 工具執行失敗（例如參數錯誤）：交給 harness 回報給模型
            raise RuntimeError(text or "tool error")
        if isinstance(res.get("structuredContent"), dict):
            data = res["structuredContent"]
            # SDK 對非物件回傳值會包成 {"result": ...}
            return data["result"] if set(data) == {"result"} and isinstance(data["result"], dict) else data
        try:
            return json.loads(text or "{}")
        except json.JSONDecodeError:
            return {"text": text}

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()


class MCPClientManager:
    """管理兩個自建 MCP server 的連線，並依工具名稱把呼叫轉給對應的 server。"""

    def __init__(self, env_overrides: Dict[str, str] | None = None):
        self.servers: Dict[str, StdioMCPConnection] = {
            "kb_rag": StdioMCPConnection(
                "kb_rag", "src.mcp_servers.kb_rag_server", env_overrides=env_overrides
            ),
            "ecommerce_ops": StdioMCPConnection(
                "ecommerce_ops", "src.mcp_servers.ecommerce_ops_server", env_overrides=env_overrides
            ),
        }
        self.tool_to_server: Dict[str, str] = {}
        self.all_tools: List[Dict[str, Any]] = []
        for srv_key, conn in self.servers.items():
            for tool in conn.list_tools():
                self.tool_to_server[tool["name"]] = srv_key
                tool_meta = dict(tool)
                tool_meta["mcp_server"] = srv_key
                self.all_tools.append(tool_meta)

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        srv_key = self.tool_to_server.get(tool_name)
        if not srv_key:
            raise ValueError(f"Tool '{tool_name}' is not registered in any connected MCP server.")
        return self.servers[srv_key].call_tool(tool_name, arguments)

    def close(self) -> None:
        for conn in self.servers.values():
            conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
