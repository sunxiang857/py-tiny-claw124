import json
import locale
import logging
import os
import shutil
import subprocess

from internal.schema.message import ToolDefinition
from internal.tools.registry import BaseTool

log = logging.getLogger("claw")

# bash 底层逻辑边界之一：30 秒超时保护，防止模型执行的命令把引擎挂死
BASH_TIMEOUT = 30
# 长度截断：终端输出同样限制字节数，保护 Context 不被撑爆
MAX_OUTPUT_BYTES = 8000


def _decode(data: bytes | None) -> str:
    """把命令输出解码成字符串。

    Windows 上很多命令（ipconfig / chcp 936 的 cmd）输出的是 GBK，
    直接按 UTF-8 解码会在读取线程里抛 UnicodeDecodeError，stdout 变成 None，
    后面字符串拼接就会崩。这里按 utf-8 -> 系统编码 -> gbk 依次尝试，
    最后用 replace 兜底，保证任何输出都不会让工具挂掉。
    """
    if not data:
        return ""
    for enc in ("utf-8", locale.getpreferredencoding(False), "gbk"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def _shell_command(command: str) -> list[str]:
    """返回执行 shell 命令的参数列表。

    优先使用 bash（PPT 设计的目标形态）；在 Windows 上若没有 bash，则回退到
    cmd /c，保证工具在开发者机器上真正可运行。这也契合 YOLO 哲学——
    把 OS 能力直接还给模型，用自然语言驱动 bash / cmd。
    """
    if shutil.which("bash"):
        return ["bash", "-c", command]
    if os.name == "nt":
        return ["cmd", "/c", command]
    return ["sh", "-c", command]


class BashTool(BaseTool):
    """终极原语：在当前工作区执行任意 shell 命令（图灵完备四原语之 bash）。

    一个参数 command，无限能力——模型用自然语言生成命令，即可驱动 git / grep /
    curl / npm 等任何 CLI 工具，实现对操作系统的终极降维打击。
    """

    # bash 能执行任意命令（可能写文件、删文件），保守起见一律视为涉写，
    # 所在整轮按序串行，绝不与其他调用并发。
    is_read_only = False

    def __init__(self, work_dir: str):
        self.work_dir = work_dir

    def name(self) -> str:
        return "bash"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name(),
            description=(
                "在当前工作区执行任意的 bash 命令。支持链式命令(如 &&)。"
                "返回标准输出(stdout)和标准错误(stderr)。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "要执行的 bash 命令",
                    },
                },
                "required": ["command"],
            },
        )

    def execute(self, args: str) -> str:
        try:
            input_args = json.loads(args)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"参数解析失败: {e}") from e

        command = input_args.get("command", "")
        if not command:
            raise RuntimeError("缺少必填参数 command")

        # 30 秒超时保护 + 工作区约束（cwd 锁定在工作区内执行）
        # 注意：这里不用 text=True，而是自己按 utf-8/gbk 解码，
        # 否则 Windows 命令输出的 GBK 中文会让读取线程直接抛异常。
        try:
            proc = subprocess.run(
                _shell_command(command),
                cwd=self.work_dir,
                capture_output=True,
                timeout=BASH_TIMEOUT,
            )
        except subprocess.TimeoutExpired as e:
            # 自纠错回传：即便超时，也把已产生的 stdout/stderr 合并返回
            partial = _decode(e.stdout) + _decode(e.stderr)
            return partial + "\n[警告: 命令执行超时(30s)，已被系统强制终止。]"

        output_str = _decode(proc.stdout) + _decode(proc.stderr)

        # 自纠错回传：非零退出码不抛异常，而是把 exit status 和输出原样返回给模型
        if proc.returncode != 0:
            return f"执行报错: exit status {proc.returncode}\n输出:\n{output_str}"

        if output_str == "":
            return "命令执行成功，无终端输出。"

        # 长度截断：守住 Context 生命线
        if len(output_str) > MAX_OUTPUT_BYTES:
            return (
                f"{output_str[:MAX_OUTPUT_BYTES]}\n\n"
                f"...[终端输出过长，已截断至前 {MAX_OUTPUT_BYTES} 字节]..."
            )

        return output_str
