import json
import logging
import os
import time

from internal.schema.message import ToolDefinition
from internal.tools.registry import BaseTool

log = logging.getLogger("claw")

# 防御上下文爆炸：超长文件只保留前 8000 字节
MAX_READ_BYTES = 8000


class ReadFileTool(BaseTool):
    """物理工具：读取工作区内指定路径的文件内容。

    大模型是冲动且无知的，一切可能导致 OOM 或超支的风险必须在执行层被死死按住，
    因此这里主动加入基于长度的截断防御。
    """

    # 只读工具：允许与同一轮的其他只读调用并发执行
    is_read_only = True

    def __init__(self, work_dir: str):
        self.work_dir = work_dir

    def name(self) -> str:
        return "read_file"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name(),
            description="读取指定路径的文件内容。请提供相对工作区的路径。",
            input_schema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "要读取的文件路径，如 cmd/claw/main.py",
                    },
                },
                "required": ["path"],
            },
        )

    def execute(self, args: str) -> str:
        try:
            input_args = json.loads(args)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"参数解析失败: {e}") from e

        path = input_args.get("path", "")
        if not path:
            raise RuntimeError("缺少必填参数 path")

        # 可选的教学演示开关：给只读操作加一点模拟 IO 延迟，
        # 用来在日志里放大"并发 vs 串行"的耗时差异。默认 0，不影响真实运行。
        delay = float(os.getenv("TINYCLAW_READ_DELAY", "0") or 0)
        if delay > 0:
            time.sleep(delay)

        full_path = os.path.join(self.work_dir, path)
        try:
            with open(full_path, "rb") as f:
                content = f.read()
        except OSError as e:
            raise RuntimeError(f"读取文件失败，请确认路径是否正确: {e}") from e

        # 归一化换行符：Windows 文件里的 \r\n 若原样返回，写回文件时会被
        # 再次转换成 \r\r\n，汇总结果里每行之间就会多出一个空行。
        text = content.decode("utf-8", errors="replace").replace("\r\n", "\n")

        # 防御上下文爆炸：超长文件只保留前 8000 字节
        if len(content) > MAX_READ_BYTES:
            truncated = text[:MAX_READ_BYTES]
            return (
                f"{truncated}\n\n"
                f"...[由于内容过长，已被系统截断至前 {MAX_READ_BYTES} 字节]..."
            )
        return text
