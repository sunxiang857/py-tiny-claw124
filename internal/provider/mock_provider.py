from internal.provider.interface import LLMProvider
from internal.schema.message import Message, ToolCall, ROLE_ASSISTANT


class MockProvider(LLMProvider):
    """一个简单的 Mock，每次调用都返回固定的工具调用请求"""

    def generate(self, messages, available_tools=None):
        # 模拟第一轮：请求调用 get_weather
        if len(messages) == 1:  # 只有初始 user 消息
            return Message(
                role=ROLE_ASSISTANT,
                content="我来帮您查询一下北京的天气。",
                tool_calls=[
                    ToolCall(
                        id="call_mock_001",
                        name="get_weather",
                        arguments={"city": "北京"},
                    )
                ],
            )
        # 模拟后续轮次：直接回复结果
        return Message(
            role=ROLE_ASSISTANT,
            content="根据查询结果，北京今天晴天，25度，非常适合跑步！",
            tool_calls=[],
        )