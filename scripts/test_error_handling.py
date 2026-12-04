"""验证大作业要求 3「出错不崩溃」：工具失败时 Registry 统一兜底。

刻意构造 4 种失败/正常情况，检查 Registry 是否把异常转成
ToolResult(is_error=True) 回传，而不是把异常抛给引擎导致程序退出。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from internal.schema.message import ToolCall  # noqa: E402
from internal.tools.bash import BashTool  # noqa: E402
from internal.tools.edit_file import EditFileTool  # noqa: E402
from internal.tools.read_file import ReadFileTool  # noqa: E402
from internal.tools.registry import new_registry  # noqa: E402
from internal.tools.write_file import WriteFileTool  # noqa: E402

work_dir = str(ROOT / "workspace")
registry = new_registry()
for tool in (ReadFileTool(work_dir), WriteFileTool(work_dir),
             EditFileTool(work_dir), BashTool(work_dir)):
    registry.register(tool)

print("=== Registry 异常兜底验证（4 个用例）===")
cases = [
    ("① 读取不存在的文件", ToolCall("err_1", "read_file",
                                {"path": "no_such_file.log"})),
    ("② edit_file 找不到 old_text", ToolCall("err_2", "edit_file",
                                          {"path": "config.ini",
                                           "old_text": "这段文本根本不存在",
                                           "new_text": "x"})),
    ("③ 正常命令作对照", ToolCall("err_3", "bash",
                              {"command": "echo tiny-claw-ok"})),
    ("④ 调用未注册的工具", ToolCall("err_4", "not_a_tool", {"x": 1})),
]

for title, call in cases:
    result = registry.execute(call)
    print(f"{title} | {call.name}({call.arguments})")
    print(f"   is_error = {result.is_error}")
    print(f"   回传给模型的 output = {result.output.strip()[:220]}")

print("=== 结论：Registry 全程未抛出异常，引擎可继续把错误交给模型自纠错 ===")
