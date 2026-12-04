"""OpenAI 兼容协议 Provider —— 零第三方依赖实现。

DeepSeek / OpenAI 以及各类兼容服务都遵循同一套 Chat Completions HTTP 协议，
因此这里直接用标准库 urllib.request 发请求，不再依赖 openai SDK。
"""
import json
import os
import urllib.error
import urllib.request
from typing import Any

from internal.provider.interface import LLMProvider
from internal.schema.message import (
    Message,
    ToolCall,
    ToolDefinition,
    ROLE_SYSTEM,
    ROLE_USER,
    ROLE_ASSISTANT,
    ROLE_TOOL,
)

# DeepSeek 兼容 OpenAI 协议，只需替换 base_url 即可复用本适配器
DEEPSEEK_BASE_URL = "https://api.deepseek.com"


def _dump_arguments(arguments: Any) -> str:
    """OpenAI / DeepSeek 要求 function.arguments 是 JSON 字符串"""
    if isinstance(arguments, str):
        return arguments
    return json.dumps(arguments, ensure_ascii=False)


def _load_arguments(arguments: Any) -> dict[str, Any]:
    """把模型返回的 JSON 字符串还原成 dict，便于框架内部使用"""
    if isinstance(arguments, dict):
        return arguments
    if not arguments:
        return {}
    try:
        return json.loads(arguments)
    except json.JSONDecodeError:
        return {}


class OpenAIProvider(LLMProvider):
    """OpenAI 兼容协议适配器（同时服务于 OpenAI 与 DeepSeek）"""

    def __init__(self, api_key: str, model: str,
                 base_url: str = DEEPSEEK_BASE_URL, timeout: int = 60):
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.url = base_url.rstrip("/") + "/chat/completions"

    # ------------------------------------------------------------------
    # 第 0 步：一次裸 HTTP POST，把所有网络/协议异常翻译成可读的 RuntimeError
    # ------------------------------------------------------------------
    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.url,
            data=body,
            headers={
                "Authorization": "Bearer " + self.api_key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        masked = self.api_key[:6] + "****" + self.api_key[-4:]
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(
                f"HTTP {e.code} | key={masked} | {detail}"
            ) from None
        except urllib.error.URLError as e:
            raise RuntimeError(f"网络不可达：{e.reason}") from None
        except TimeoutError:
            raise RuntimeError(f"请求超时（{self.timeout}s）") from None

        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            raise RuntimeError("模型返回不是合法 JSON：" + raw[:200]) from None

    def ping(self) -> None:
        """启动前的轻量连通性校验：只生成 1 个 token，几乎不消耗额度。"""
        self._post({
            "model": self.model,
            "messages": [{"role": ROLE_USER, "content": "ping"}],
            "max_tokens": 1,
        })

    def generate(
        self,
        msgs: list[Message],
        available_tools: list[ToolDefinition] | None = None,
    ) -> Message:
        # ==================================================
        # 第 1 步：内部 Message -> OpenAI 消息格式
        # 1. system 消息
        # 2. 普通 user 消息
        # 3. 带 tool_call_id 的工具结果消息
        # 4. assistant 消息
        # 5. assistant 中的 tool_calls
        # ==================================================
        openai_msgs: list[dict[str, Any]] = []
        for msg in msgs:
            # 1) system 消息
            if msg.role == ROLE_SYSTEM:
                openai_msgs.append({"role": ROLE_SYSTEM, "content": msg.content})

            # 2) user 消息：若携带 tool_call_id，说明它是工具执行结果
            elif msg.role == ROLE_USER:
                if msg.tool_call_id != "":
                    openai_msgs.append({
                        "role": ROLE_TOOL,
                        "content": msg.content,
                        "tool_call_id": msg.tool_call_id,
                    })
                else:
                    openai_msgs.append({"role": ROLE_USER, "content": msg.content})

            # 3) 显式的工具结果消息（role=tool）
            elif msg.role == ROLE_TOOL:
                openai_msgs.append({
                    "role": ROLE_TOOL,
                    "content": msg.content,
                    "tool_call_id": msg.tool_call_id,
                })

            # 4) assistant 消息（5. 可能携带 tool_calls）
            elif msg.role == ROLE_ASSISTANT:
                ast_param: dict[str, Any] = {"role": ROLE_ASSISTANT}
                # 部分兼容服务要求 assistant 必须带 content，这里给空串兜底
                ast_param["content"] = msg.content or ""
                if len(msg.tool_calls) > 0:
                    tool_calls = []
                    for tc in msg.tool_calls:
                        tool_calls.append({
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": _dump_arguments(tc.arguments),
                            },
                        })
                    ast_param["tool_calls"] = tool_calls
                openai_msgs.append(ast_param)

        # ==================================================
        # 第 2 步：ToolDefinition -> OpenAI tools 格式，并调用模型
        # ==================================================
        openai_tools = []
        for tool_def in available_tools or []:
            openai_tools.append({
                "type": "function",
                "function": {
                    "name": tool_def.name,
                    "description": tool_def.description,
                    "parameters": tool_def.input_schema,
                },
            })

        params: dict[str, Any] = {"model": self.model, "messages": openai_msgs}
        if openai_tools:
            params["tools"] = openai_tools

        resp = self._post(params)

        # ==================================================
        # 第 3 步：模型响应 -> 内部统一 Message
        # ==================================================
        try:
            choice = resp["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise RuntimeError("响应缺少 choices[0].message：" + str(resp)[:200]) from None

        result_msg = Message(
            role=ROLE_ASSISTANT,
            content=choice.get("content") or "",
        )

        # 慢思考模型（如 deepseek-reasoner）会额外返回推理过程
        reasoning_content = choice.get("reasoning_content")
        if reasoning_content:
            result_msg.reasoning_content = reasoning_content

        for tc in choice.get("tool_calls") or []:
            if tc.get("type") == "function":
                fn = tc.get("function") or {}
                result_msg.tool_calls.append(
                    ToolCall(
                        id=tc.get("id", ""),
                        name=fn.get("name", ""),
                        arguments=_load_arguments(fn.get("arguments")),
                    )
                )

        return result_msg


def new_deepseek_provider(model: str) -> OpenAIProvider:
    """构造 DeepSeek Provider（走 OpenAI 兼容协议，标准库直连）"""
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        raise RuntimeError("请设置 DEEPSEEK_API_KEY 环境变量")

    # 允许通过 .env 覆盖 base_url（例如换成其他 OpenAI 兼容服务）
    base_url = os.getenv("DEEPSEEK_BASE_URL", DEEPSEEK_BASE_URL)
    timeout = int(os.getenv("DEEPSEEK_TIMEOUT", "60"))
    return OpenAIProvider(api_key=api_key, model=model,
                          base_url=base_url, timeout=timeout)
