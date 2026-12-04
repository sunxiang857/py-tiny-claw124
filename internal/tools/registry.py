"""工具注册中心（Registry）：登记、暴露 Schema、统一执行、异常兜底。

引擎只依赖 Registry 暴露的三件事：get_available_tools / is_read_only / execute，
完全不需要知道 read_file、write_file、edit_file、bash 各自的实现细节。
"""
import json
import logging
from abc import ABC, abstractmethod

from internal.schema.message import ToolCall, ToolDefinition, ToolResult

log = logging.getLogger("claw")


class BaseTool(ABC):
    is_read_only: bool = False

    @abstractmethod
    def name(self) -> str:
        """工具名称，模型据此发起调用"""
        ...

    @abstractmethod
    def definition(self) -> ToolDefinition:
        """暴露给大模型的能力描述与 JSON Schema"""
        ...

    @abstractmethod
    def execute(self, args: str) -> str:
        """执行工具。

        :param args: 原始 JSON 字符串（由 Registry 下发），工具自行解析。
        :return: 工具输出字符串；失败时抛异常，由 Registry 统一兜底。
        """
        ...


class Registry(ABC):
    """Registry 扮演"注册表 + 路由器（Router）"角色"""

    @abstractmethod
    def register(self, tool: BaseTool):
        """动态挂载（Register）：随时插拔新的工具实现"""
        ...

    @abstractmethod
    def get_available_tools(self) -> list[ToolDefinition]:
        """描述暴露（Expose Schema）：返回当前可用工具的定义列表"""
        ...

    @abstractmethod
    def is_read_only(self, name: str) -> bool:
        """查询工具是否为只读；未注册的工具一律返回 False（按涉写处理）"""
        ...

    @abstractmethod
    def execute(self, call: ToolCall) -> ToolResult:
        """路由分发与执行（Dispatch & Execute）：按名字找到工具并执行"""
        ...


class RegistryImpl(Registry):
    """Registry 的真实实现"""

    def __init__(self):
        # name -> BaseTool，路由表
        self.tools: dict[str, BaseTool] = {}

    def register(self, tool: BaseTool):
        name = tool.name()
        if name in self.tools:
            log.info("[Warning] 工具 '%s' 已被注册，将被覆盖。", name)
        self.tools[name] = tool
        tag = "只读 / 可并发" if getattr(tool, "is_read_only", False) else "涉写 / 须串行"
        log.info("[Registry] 挂载工具 %-11s -> %s", name, tag)

    def get_available_tools(self) -> list[ToolDefinition]:
        return [tool.definition() for tool in self.tools.values()]

    def is_read_only(self, name: str) -> bool:
        tool = self.tools.get(name)
        if tool is None:
            # 未知工具按"涉写"处理，宁可串行，不可冒险并发
            return False
        return bool(getattr(tool, "is_read_only", False))

    def execute(self, call: ToolCall) -> ToolResult:
        tool = self.tools.get(call.name)
        if tool is None:
            return ToolResult(
                tool_call_id=call.id,
                output=f"Error: 系统中不存在名为 '{call.name}' 的工具。可用工具：{list(self.tools)}",
                is_error=True,
            )

        # BaseTool.execute 约定接收"原始 JSON 字符串"；框架内部 ToolCall.arguments
        # 已是由 Provider 解析好的 dict，这里序列化后下发，保持执行层与上层解耦。
        try:
            if isinstance(call.arguments, str):
                args_str = call.arguments
            else:
                args_str = json.dumps(call.arguments, ensure_ascii=False)
        except (TypeError, ValueError) as e:
            return ToolResult(
                tool_call_id=call.id,
                output=f"Error serializing arguments: {e}",
                is_error=True,
            )

        # 统一执行与异常兜底：工具执行失败绝不把异常抛给引擎，
        # 而是转成带 is_error 标记的 ToolResult 回传大模型，让它自行纠正。
        try:
            output = tool.execute(args_str)
        except Exception as e:  # noqa: BLE001 - 工具层异常需要被统一吞下并回传
            return ToolResult(
                tool_call_id=call.id,
                output=f"Error executing {call.name}: {type(e).__name__}: {e}",
                is_error=True,
            )

        return ToolResult(tool_call_id=call.id, output=output, is_error=False)


def new_registry() -> Registry:
    """构造函数"""
    return RegistryImpl()
