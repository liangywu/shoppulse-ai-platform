import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class StdioMCPConnection:
    """Spawns a custom MCP server subprocess and communicates via JSON-RPC 2.0 over stdio."""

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
        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"MCP server {self.name} closed unexpectedly: {err}")
        resp = json.loads(line)
        if "error" in resp:
            raise RuntimeError(f"MCP error from {self.name}: {resp['error']}")
        return resp.get("result", {})

    def _initialize(self) -> None:
        self._send("initialize", {"clientInfo": {"name": "shoppulse-harness", "version": "1.0.0"}})
        self._send("notifications/initialized", notify=True)

    def list_tools(self) -> List[Dict[str, Any]]:
        return self._send("tools/list").get("tools", [])

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        res = self._send("tools/call", {"name": tool_name, "arguments": arguments})
        if "structuredContent" in res:
            return res["structuredContent"]
        return json.loads(res.get("content", [{}])[0].get("text", "{}"))

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()


class MCPClientManager:
    """Manages connections to both custom MCP servers and routes tool calls."""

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
