import json
import logging

from internal.schema.message import ToolDefinition
from internal.tools.registry import BaseTool, RegistryImpl

log = logging.getLogger("claw")


class MockBashTool(BaseTool):
    """离线假手脚：模拟 bash，不真正执行命令，只回显，便于脱离 API 测试引擎。"""

    def name(self) -> str:
        return "bash"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name(),
            description="(mock) 模拟 bash 命令执行，仅用于离线测试。",
            input_schema={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "要执行的命令"},
                },
                "required": ["command"],
            },
        )

    def execute(self, args: str) -> str:
        cmd = json.loads(args).get("command", "")
        return f"(mock) 执行了命令: {cmd}\n-rw-r--r-- 1 user group 234 main.py"


def new_mock_registry() -> RegistryImpl:
    """构造一个离线可用的假注册表（仅 bash），用于脱离 LLM API 的引擎冒烟测试。"""
    reg = RegistryImpl()
    reg.register(MockBashTool())
    return reg
