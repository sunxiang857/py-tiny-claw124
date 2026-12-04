import json
import logging
import os

from internal.schema.message import ToolDefinition
from internal.tools.registry import BaseTool

log = logging.getLogger("claw")


class WriteFileTool(BaseTool):
    """物理工具：创建或整体覆盖写入文件（图灵完备四原语之 write）。"""

    # 写操作：所在整轮必须按序串行执行
    is_read_only = False

    def __init__(self, work_dir: str):
        self.work_dir = work_dir

    def name(self) -> str:
        return "write_file"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name(),
            description=(
                "创建或覆盖写入一个文件。如果目录不存在会自动创建。"
                "请提供相对于工作区的相对路径。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "要写入的文件路径，如 src/main.py",
                    },
                    "content": {
                        "type": "string",
                        "description": "要写入的完整文件内容",
                    },
                },
                "required": ["path", "content"],
            },
        )

    def execute(self, args: str) -> str:
        try:
            input_args = json.loads(args)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"参数解析失败: {e}") from e

        path = input_args.get("path", "")
        content = input_args.get("content", "")
        if not path:
            raise RuntimeError("缺少必填参数 path")

        full_path = os.path.join(self.work_dir, path)
        # 自动创建父目录
        try:
            parent = os.path.dirname(full_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
        except OSError as e:
            raise RuntimeError(f"创建父目录失败: {e}") from e

        try:
            with open(full_path, "w", encoding="utf-8") as f:
                f.write(content)
        except OSError as e:
            raise RuntimeError(f"写入文件失败: {e}") from e

        return f"成功将内容写入到文件: {path}"
