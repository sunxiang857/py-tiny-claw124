"""离线剧本 Provider（无需 API Key 即可验证引擎）。

它按预写好的剧本模拟模型的两阶段输出：
  * available_tools=None  -> 视为 Phase 1（慢思考），返回 plan 步骤；
  * available_tools=list  -> 视为 Phase 2（ReAct），依次返回 action 步骤。
"""
from internal.provider.interface import LLMProvider
from internal.schema.message import Message, ToolCall, ROLE_ASSISTANT


def _resolve(value, messages):
    """剧本项支持函数形式，用于根据上下文动态生成内容。"""
    return value(messages) if callable(value) else value


class ScriptedProvider(LLMProvider):
    def __init__(self, scenarios: dict):
        self.scenarios = scenarios
        self.steps: list[dict] = []
        self.cursor = 0
        self.scene_name = "default"

    def pick(self, user_text: str) -> str:
        """按终端输入里的关键词挑一个剧本；每句话都是一次新任务，指针归零。"""
        chosen = "default"
        for name, cfg in self.scenarios.items():
            if any(k.lower() in user_text.lower() for k in cfg.get("keywords", [])):
                chosen = name
                break
        self.scene_name = chosen
        self.steps = self.scenarios[chosen]["steps"]
        self.cursor = 0
        return chosen

    def generate(self, messages, available_tools=None) -> Message:
        phase = "plan" if not available_tools else "action"
        step = None
        while self.cursor < len(self.steps):
            candidate = self.steps[self.cursor]
            self.cursor += 1
            if candidate["phase"] == phase:
                step = candidate
                break
        if step is None:
            # 剧本耗尽：安全收尾，不再请求工具，避免引擎空转
            return Message(
                role=ROLE_ASSISTANT,
                content="[最终回答] 离线剧本已执行完毕，任务完成。",
                tool_calls=[],
            )

        content = _resolve(step.get("content", ""), messages)
        raw_calls = _resolve(step.get("tool_calls", []), messages) or []
        calls = [
            ToolCall(
                id=f"call_{self.scene_name}_s{self.cursor}_{i + 1}",
                name=c["name"],
                arguments=_resolve(c["arguments"], messages),
            )
            for i, c in enumerate(raw_calls)
        ]
        return Message(role=ROLE_ASSISTANT, content=content, tool_calls=calls)
