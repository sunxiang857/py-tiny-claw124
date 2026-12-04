from abc import ABC, abstractmethod
from internal.schema.message import Message, ToolDefinition


class LLMProvider(ABC):
    """LLMProvider 定义了与大模型通信的统一接口"""

    @abstractmethod
    def generate(
        self,
        messages: list[Message],
        available_tools: list[ToolDefinition] | None = None,
    ) -> Message:
        """
        接收当前上下文历史消息和可用工具列表，返回模型响应（Message格式）
        """
        pass