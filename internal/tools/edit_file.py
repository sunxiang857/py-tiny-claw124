import json
import logging
import os

from internal.schema.message import ToolDefinition
from internal.tools.registry import BaseTool

log = logging.getLogger("claw")


def _line_indent(line: str) -> int:
    """返回该行前导空白字符的数量"""
    return len(line) - len(line.lstrip())


def fuzzy_replace(original_content: str, old_text: str, new_text: str) -> str:
    """四级降级匹配：精确 -> 换行符归一化 -> 去首尾空白 -> 逐行去缩进。

    像一副"宽容的眼镜"，自动矫正大模型因概率预测带来的缩进/换行幻觉，
    但始终以"唯一性"为闸门——0 处或多处命中都报错回传模型。
    """
    # L1: 精确匹配（最快最安全的首选路径）
    count = original_content.count(old_text)
    if count == 1:
        return original_content.replace(old_text, new_text, 1)
    if count > 1:
        raise RuntimeError(
            f"old_text 匹配到了 {count} 处，请提供更多的上下文代码以确保唯一性"
        )

    # L2: 换行符归一化（解决 Windows vs Unix 换行符导致的幻觉）
    normalized_content = original_content.replace("\r\n", "\n")
    normalized_old = old_text.replace("\r\n", "\n")
    count = normalized_content.count(normalized_old)
    if count == 1:
        return normalized_content.replace(normalized_old, new_text, 1)

    # L3: Trim Space 匹配（忽略整个代码块首尾的多余空行后再比对）
    trimmed_old = normalized_old.strip()
    if trimmed_old != "":
        count = normalized_content.count(trimmed_old)
        if count == 1:
            return normalized_content.replace(trimmed_old, new_text, 1)

    # L4: 逐行去缩进匹配（核心容错）
    return line_by_line_replace(normalized_content, normalized_old, new_text)


def line_by_line_replace(content: str, old_text: str, new_text: str) -> str:
    """L4：滑动窗口逐行比对（容忍模型给出的缩进偏差），并保真缩进。

    被替换块首行的原有缩进（base_indent）会被提取出来，new_text 则按自身内部
    相对缩进（以最浅非空行为基准）整体对齐到 base_indent——这样即便模型在
    old_text 上丢了缩进、也能在 new_text 上保住嵌套层级，避免深层代码缩进崩塌。
    """
    content_lines = content.split("\n")
    old_lines = old_text.strip().split("\n")
    if len(old_lines) == 0 or len(content_lines) < len(old_lines):
        raise RuntimeError("找不到该代码片段")

    # 每一行都去掉首尾空白后再比较，容忍模型给出的缩进偏差
    old_stripped = [line.strip() for line in old_lines]

    match_count = 0
    match_start = -1
    match_end = -1
    for i in range(len(content_lines) - len(old_lines) + 1):
        is_match = True
        for j in range(len(old_lines)):
            if content_lines[i + j].strip() != old_stripped[j]:
                is_match = False
                break
        if is_match:
            match_count += 1
            match_start = i
            match_end = i + len(old_lines)

    if match_count == 0:
        raise RuntimeError("在文件中未找到 old_text，请检查内容和缩进")
    if match_count > 1:
        raise RuntimeError(
            f"模糊匹配到了 {match_count} 处代码，请提供更多上下文以定位"
        )

    # 基础缩进前缀：被替换块首行的原有缩进
    base_indent = " " * _line_indent(content_lines[match_start])

    # 提取 new_text 内部相对缩进（以最浅非空行为基准），再整体对齐到 base_indent
    new_raw_lines = new_text.split("\n")
    non_empty = [ln for ln in new_raw_lines if ln.strip() != ""]
    min_indent = min(_line_indent(ln) for ln in non_empty) if non_empty else 0

    new_lines = []
    for ln in new_raw_lines:
        if ln.strip() == "":
            # 保留空行（不补缩进，避免产生多余空白行）
            new_lines.append("")
        else:
            shift = _line_indent(ln) - min_indent
            new_lines.append(base_indent + " " * shift + ln.strip())

    return "\n".join(content_lines[:match_start] + new_lines + content_lines[match_end:])


class EditFileTool(BaseTool):
    """物理工具：对现有文件做局部字符串替换（图灵完备四原语之 edit）。

    相比 write_file 全量重写，edit_file 是"外科手术刀"：更省 Token、更安全。
    description 是写给大模型看的"使用说明书"——Schema 设计也是提示词工程。
    """

    # 写操作：所在整轮必须按序串行执行
    is_read_only = False

    def __init__(self, work_dir: str):
        self.work_dir = work_dir

    def name(self) -> str:
        return "edit_file"

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name(),
            description=(
                "对现有文件进行局部的字符串替换。这比重写整个文件更安全、"
                "更快速。请提供足够的 old_text 上下文以确保匹配的唯一性。"
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "要修改的文件路径",
                    },
                    "old_text": {
                        "type": "string",
                        "description": (
                            "文件中原有的文本。必须包含足够的上下文，"
                            "以确保在文件中的唯一性。"
                        ),
                    },
                    "new_text": {
                        "type": "string",
                        "description": "要替换成的新文本",
                    },
                },
                "required": ["path", "old_text", "new_text"],
            },
        )

    def execute(self, args: str) -> str:
        try:
            input_args = json.loads(args)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"参数解析失败: {e}") from e

        path = input_args.get("path", "")
        old_text = input_args.get("old_text", "")
        new_text = input_args.get("new_text", "")
        if not path:
            raise RuntimeError("缺少必填参数 path")

        full_path = os.path.join(self.work_dir, path)
        # 1. 读取原文件
        try:
            with open(full_path, "r", encoding="utf-8") as f:
                original_content = f.read()
        except OSError as e:
            raise RuntimeError(f"读取文件失败，请确认路径是否正确: {e}") from e

        # 2. 四级模糊匹配替换
        new_content = fuzzy_replace(original_content, old_text, new_text)

        # 3. 写回文件
        try:
            with open(full_path, "w", encoding="utf-8") as f:
                f.write(new_content)
        except OSError as e:
            raise RuntimeError(f"写回文件失败: {e}") from e

        return f"✅ 成功修改文件: {path}"
