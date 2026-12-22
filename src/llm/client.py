"""LLM 與 Embedding 用戶端：透過 OpenAI 相容端點呼叫真正的模型。

- 預設連本機 Ollama（qwen3:8b、bge-m3），換成雲端只要改 .env。
- 使用模型原生的 tool calling：工具 schema 交給模型，由模型決定呼叫哪個工具、帶什麼參數。
- 呼叫失敗一律丟出 LLMError，由 harness 記錄成 LLM_ERROR。不會退回任何寫死的規則假裝成功。
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List

from openai import OpenAI

from config.settings import Settings


THINK_RE = re.compile(r"<think>.*?</think>", re.S)


class LLMError(RuntimeError):
    """模型呼叫失敗（連不上、逾時、回傳格式錯誤）。"""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments_raw: str


@dataclass
class ChatResult:
    content: str
    tool_calls: List[ToolCall]
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float
    model: str
    assistant_message: Dict[str, Any] = field(default_factory=dict)
    recovered_from_text: bool = False  # 工具呼叫是從文字內容還原的（見 recover_text_tool_calls）


def mcp_tools_to_openai(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把 MCP 的 tools/list 結果轉成 OpenAI tools 格式。"""
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("inputSchema") or {"type": "object", "properties": {}},
            },
        }
        for t in tools
    ]


def recover_text_tool_calls(content: str, tool_names: set[str]) -> List[ToolCall]:
    """有些本地模型（例如 qwen2.5 搭配部分 Ollama 版本）會把工具呼叫寫成文字，
    像 `<tool_call>{"name": "...", "arguments": {...}}</tool_call>`，而不是放在 tool_calls 欄位。
    這裡把文字裡「名稱是已登錄工具」的 JSON 物件還原成工具呼叫；其他內容一律不採用。"""
    calls: List[ToolCall] = []
    decoder = json.JSONDecoder()
    i = 0
    while (i := content.find("{", i)) != -1:
        try:
            obj, end = decoder.raw_decode(content, i)
        except json.JSONDecodeError:
            i += 1
            continue
        if isinstance(obj, dict) and obj.get("name") in tool_names:
            args = obj.get("arguments", obj.get("parameters", {}))
            raw = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
            calls.append(ToolCall(id=f"text_call_{len(calls)}", name=obj["name"], arguments_raw=raw))
        i = end
    return calls


def parse_ollama_chat(data: Dict[str, Any], fallback_model: str) -> tuple[str, List[ToolCall], int, int, str]:
    """解析 Ollama 原生 /api/chat 回應：content、tool_calls、prompt/completion tokens、model。"""
    msg = data.get("message") or {}
    calls: List[ToolCall] = []
    for i, c in enumerate(msg.get("tool_calls") or []):
        fn = c.get("function") or {}
        args = fn.get("arguments") or {}
        raw = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
        calls.append(ToolCall(id=c.get("id") or f"call_{i}", name=fn.get("name", ""), arguments_raw=raw))
    content = THINK_RE.sub("", msg.get("content") or "").strip()
    return (content, calls, int(data.get("prompt_eval_count") or 0),
            int(data.get("eval_count") or 0), data.get("model") or fallback_model)


class LLMClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.model = settings.llm_model
        self._client = OpenAI(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            timeout=settings.llm_timeout_sec,
            max_retries=1,
        )

    def _prepare(self, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """qwen3 預設會先輸出一段思考（<think>…</think>），CPU 上很慢。
        設定 LLM_DISABLE_THINKING=true 時，在 system prompt 最後加上 qwen3 的 /no_think 開關（各版 Ollama 都適用）。"""
        if not (self.settings.llm_disable_thinking and "qwen3" in self.model.lower()):
            return messages
        out = [dict(m) for m in messages]
        # /no_think 放在最後一則 user 訊息才有效；只放 system 時部分 Ollama 版本會忽略，
        # 模型把輸出上限全花在 <think> 上，工具呼叫與回覆都出不來（2026-12-22 實測）。
        for m in reversed(out):
            if m.get("role") == "user" and isinstance(m.get("content"), str):
                if "/no_think" not in m["content"]:
                    m["content"] = f"{m['content']}\n/no_think"
                break
        else:
            out.insert(0, {"role": "system", "content": "/no_think"})
        return out

    def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]] | None = None,
        temperature: float = 0.0,
        json_mode: bool = False,
        max_tokens: int | None = None,
        tool_choice: str | None = None,
    ) -> ChatResult:
        if "11434" in self.settings.llm_base_url:
            # 本機 Ollama 走原生 /api/chat：think=false 才真的關掉思考。
            # OpenAI 相容端點會忽略 /no_think、reasoning_effort 與 tool_choice，
            # qwen3:4b 因此只敘述計畫、不呼叫工具（2026-12-22 實測三次）。
            return self._chat_ollama_native(messages, tools, temperature, json_mode, max_tokens)
        kwargs: Dict[str, Any] = {"model": self.model, "messages": self._prepare(messages), "temperature": temperature,
                                  "max_tokens": max_tokens or self.settings.llm_max_tokens}
        if self.settings.llm_disable_thinking and "qwen3" in self.model.lower():
            # Ollama OpenAI 相容端點：reasoning_effort=none 關閉思考（與 /no_think 雙保險）
            kwargs["extra_body"] = {"reasoning_effort": "none"}
        if tools:
            kwargs["tools"] = tools
            if tool_choice:
                kwargs["tool_choice"] = tool_choice
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        t0 = time.perf_counter()
        try:
            r = self._client.chat.completions.create(**kwargs)
        except Exception as exc:  # 連線錯誤、逾時、模型不存在……
            raise LLMError(f"{type(exc).__name__}: {exc}") from exc
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)

        msg = r.choices[0].message
        calls = [
            ToolCall(id=c.id or f"call_{i}", name=c.function.name, arguments_raw=c.function.arguments or "{}")
            for i, c in enumerate(msg.tool_calls or [])
        ]
        content = THINK_RE.sub("", msg.content or "").strip()  # 保險：移除模型輸出的思考過程
        recovered = False
        if not calls and tools:
            calls = recover_text_tool_calls(content, {t["function"]["name"] for t in tools})
            if calls:
                recovered, content = True, ""
        assistant_message: Dict[str, Any] = {"role": "assistant", "content": content}
        if calls:
            assistant_message["tool_calls"] = [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments_raw}}
                for c in calls
            ]
        usage = r.usage
        return ChatResult(
            content=content,
            tool_calls=calls,
            prompt_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
            latency_ms=latency_ms,
            model=r.model or self.model,
            assistant_message=assistant_message,
            recovered_from_text=recovered,
        )

    def _chat_ollama_native(self, messages, tools, temperature, json_mode, max_tokens) -> ChatResult:
        base = self.settings.llm_base_url.rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3]
        # 轉換訊息格式：assistant tool_calls 的 arguments 要物件；tool 結果要帶 tool_name
        name_by_id: Dict[str, str] = {}
        native_messages: List[Dict[str, Any]] = []
        for m in self._prepare(messages):
            role = m.get("role")
            if role == "assistant" and m.get("tool_calls"):
                tcs = []
                for c in m["tool_calls"]:
                    fn = c.get("function") or {}
                    name_by_id[c.get("id", "")] = fn.get("name", "")
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    tcs.append({"function": {"name": fn.get("name", ""), "arguments": args}})
                native_messages.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": tcs})
            elif role == "tool":
                native_messages.append({"role": "tool", "content": m.get("content") or "",
                                        "tool_name": name_by_id.get(m.get("tool_call_id", ""), "")})
            else:
                native_messages.append({"role": role, "content": m.get("content") or ""})
        payload: Dict[str, Any] = {
            "model": self.model, "messages": native_messages, "stream": False,
            "think": not self.settings.llm_disable_thinking,
            "options": {"temperature": temperature,
                        "num_predict": max_tokens or self.settings.llm_max_tokens},
        }
        if tools:
            payload["tools"] = tools
        if json_mode:
            payload["format"] = "json"
        req = urllib.request.Request(
            f"{base}/api/chat", data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=self.settings.llm_timeout_sec) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            raise LLMError(f"{type(exc).__name__}: {exc}") from exc
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        content, calls, prompt_tokens, completion_tokens, model = parse_ollama_chat(data, self.model)
        recovered = False
        if not calls and tools:
            calls = recover_text_tool_calls(content, {t["function"]["name"] for t in tools})
            if calls:
                recovered, content = True, ""
        assistant_message: Dict[str, Any] = {"role": "assistant", "content": content}
        if calls:
            assistant_message["tool_calls"] = [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments_raw}}
                for c in calls
            ]
        return ChatResult(content=content, tool_calls=calls, prompt_tokens=prompt_tokens,
                          completion_tokens=completion_tokens, latency_ms=latency_ms, model=model,
                          assistant_message=assistant_message, recovered_from_text=recovered)

    def chat_json(self, system: str, user: str) -> tuple[Dict[str, Any], ChatResult]:
        """要求模型輸出 JSON 物件（路由、評審等用途）。"""
        res = self.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            json_mode=True,
            max_tokens=self.settings.llm_router_max_tokens,
        )
        try:
            return json.loads(res.content), res
        except json.JSONDecodeError as exc:
            raise LLMError(f"模型沒有回傳合法 JSON：{res.content[:200]}") from exc

    def ping(self) -> Dict[str, Any]:
        """健康檢查：確認端點連得上、模型存在。"""
        try:
            ids = [m.id for m in self._client.models.list().data]
        except Exception as exc:
            return {"reachable": False, "error": f"{type(exc).__name__}: {exc}"}
        return {"reachable": True, "model": self.model, "model_available": self.model in ids, "models": ids}


class Embedder:
    """呼叫 embedding 模型，把文字變成向量。"""

    def __init__(self, settings: Settings):
        self.model = settings.embed_model
        self._client = OpenAI(
            base_url=settings.embed_base_url,
            api_key=settings.embed_api_key,
            timeout=settings.llm_timeout_sec,
            max_retries=1,
        )

    def embed(self, texts: List[str]) -> List[List[float]]:
        try:
            r = self._client.embeddings.create(model=self.model, input=texts)
        except Exception as exc:
            raise LLMError(f"Embedding 失敗（{self.model}）：{type(exc).__name__}: {exc}") from exc
        return [d.embedding for d in sorted(r.data, key=lambda d: d.index)]
