"""离线验证：TerminalReporter 与终端对话模式（不调用大模型、不消耗 token）。

运行方式（在 py-tiny-claw 目录下）：
    python test_terminal.py

覆盖内容：
    1. Reporter 抽象类不能被实例化（4 个方法必须全部实现）
    2. TerminalReporter 的 4 个方法：换行符转义、超长参数截断、空内容不打印
    3. 引擎在 4 个关键时刻确实通知了汇报员（用假 Provider 跑一轮 ReAct）
    4. run_terminal 的对话循环：空输入跳过、exit/quit 退出、引擎报错不中断
"""
import io
import shutil
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from internal.engine.reporter import Reporter
from internal.engine.terminal_reporter import TerminalReporter, new_terminal_reporter

_passed = 0
_failed = 0


def check(name: str, cond: bool, detail: str = ""):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f"  ✅ {name}")
    else:
        _failed += 1
        print(f"  ❌ {name}  {detail}")


def capture(func, *args):
    """执行 func，返回它在 stdout 打印的内容。"""
    buf = io.StringIO()
    with redirect_stdout(buf):
        func(*args)
    return buf.getvalue()


# ---------------------------------------------------------------- 1. 抽象类
def test_abstract():
    print("\n[1] Reporter 抽象类")
    try:
        Reporter()  # type: ignore[abstract]
        check("Reporter 不能直接实例化", False)
    except TypeError:
        check("Reporter 不能直接实例化", True)

    class HalfReporter(Reporter):
        def on_thinking(self):
            ...

    try:
        HalfReporter()  # type: ignore[abstract]
        check("少实现一个方法就无法实例化", False)
    except TypeError:
        check("少实现一个方法就无法实例化", True)

    check("TerminalReporter 是 Reporter 的子类", isinstance(new_terminal_reporter(), Reporter))


# ------------------------------------------------- 2. TerminalReporter 输出
def test_terminal_reporter():
    print("\n[2] TerminalReporter 的输出格式")
    r = TerminalReporter()

    out = capture(r.on_thinking)
    check("on_thinking 打印思考提示", "思考中" in out, out)

    out = capture(r.on_tool_call, "read_file", '{"path": "README.md"}')
    check("on_tool_call 打印工具名", "[🛠️ 调用工具] read_file" in out, out)
    check("on_tool_call 参数前有 4 个空格", "    参数:" in out, out)

    out = capture(r.on_tool_call, "bash", '{"command": "ls -l\npwd"}')
    check("参数中的换行被转义成 \\n，保持一行", "\\n" in out and out.count("\n") == 2, repr(out))

    long_args = '{"content": "' + "x" * 300 + '"}'
    out = capture(r.on_tool_call, "write_file", long_args)
    check("超过 150 字符的参数被截断", "... (已截断)" in out, out)
    check("截断后只保留前 150 个字符", len(out.split("参数: ")[1].strip()) < 170, out)

    out = capture(r.on_tool_result, "read_file", "hello", False)
    check("成功时只打印'执行成功'，不打印输出内容", "[✅ 执行成功] read_file" in out and "hello" not in out, out)

    out = capture(r.on_tool_result, "bash", "command not found", True)
    check("失败时打印错误内容", "[❌ 执行失败] bash" in out and "错误: command not found" in out, out)

    out = capture(r.on_tool_result, "bash", "", True)
    check("错误内容为空时不打印'错误:'行", "错误:" not in out, out)

    out = capture(r.on_message, "README 里介绍了项目结构。")
    check("on_message 打印 Agent 回复", "🤖 Agent 回复:" in out and "README 里介绍了项目结构。" in out, out)

    out = capture(r.on_message, "")
    check("空内容不打印", out == "", repr(out))


# --------------------------------------------- 3. 引擎 4 个关键时刻的通知
def test_engine_notifies():
    print("\n[3] 引擎在 4 个关键时刻通知汇报员")

    from internal.engine.loop import AgentEngine
    from internal.provider.interface import LLMProvider
    from internal.schema.message import Message, ToolCall, ROLE_ASSISTANT
    from internal.tools.read_file import ReadFileTool
    from internal.tools.registry import new_registry

    class FakeProvider(LLMProvider):
        """慢思考阶段给计划；第 1 轮行动请求 read_file；第 2 轮给出最终回答。"""

        def __init__(self):
            self.turn = 0

        def generate(self, messages, available_tools=None):
            if available_tools is None:  # Phase 1 慢思考：没挂工具，只能输出计划
                return Message(role=ROLE_ASSISTANT, content="先读 README.md，再总结。")
            self.turn += 1
            if self.turn == 1:
                return Message(role=ROLE_ASSISTANT, content="我先读一下 README。",
                               tool_calls=[ToolCall(id="call_1", name="read_file",
                                                    arguments={"path": "README.md"})])
            return Message(role=ROLE_ASSISTANT, content="README 里写了项目简介。")

    class RecordingReporter(Reporter):
        def __init__(self):
            self.events = []

        def on_thinking(self):
            self.events.append("thinking")

        def on_tool_call(self, tool_name, args):
            self.events.append(f"tool_call:{tool_name}")

        def on_tool_result(self, tool_name, result, is_error):
            self.events.append(f"tool_result:{tool_name}:{is_error}")

        def on_message(self, content):
            self.events.append("message")

    work = Path(tempfile.mkdtemp(prefix="tinyclaw_test_"))
    (work / "README.md").write_text("# 演示项目\n\n这是离线验证用的文件。\n", encoding="utf-8")

    registry = new_registry()
    registry.register(ReadFileTool(str(work)))
    eng = AgentEngine(FakeProvider(), registry, str(work), True)  # 开启慢思考，好触发 on_thinking

    reporter = RecordingReporter()
    try:
        eng.run("README 里写了什么？", reporter)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    # 中间的说明文字（"我先读一下 README。"）同样会触发 on_message
    check("顺序为 on_thinking -> on_message -> on_tool_call -> on_tool_result -> on_message",
          reporter.events == ["thinking", "message", "tool_call:read_file",
                              "tool_result:read_file:False", "message"],
          str(reporter.events))

    # reporter 传 None 时不应报错（引擎只跳过汇报）
    reporter2 = RecordingReporter()
    eng.run("再读一次", None)
    check("reporter=None 时引擎照常运行、不汇报", reporter2.events == [], str(reporter2.events))


# --------------------------------------------- 4. run_terminal 对话循环
def test_run_terminal():
    print("\n[4] run_terminal 对话循环")
    from cmd.claw.main import run_terminal

    class FakeEngine:
        def __init__(self):
            self.calls = []

        def run(self, prompt, reporter=None):
            self.calls.append(prompt)
            if prompt == "让我崩溃":
                raise RuntimeError("模拟模型调用失败")

    eng = FakeEngine()
    answers = iter(["第一个问题", "", "   ", "让我崩溃", "第二个问题", "exit"])
    import builtins
    original_input = builtins.input
    builtins.input = lambda _prompt="": next(answers)
    try:
        out = capture(run_terminal, eng)
    finally:
        builtins.input = original_input

    check("空输入被跳过，只把真正的问题交给引擎",
          eng.calls == ["第一个问题", "让我崩溃", "第二个问题"], str(eng.calls))
    check("引擎抛异常时打印错误但不退出", "❌ Agent 运行崩溃: 模拟模型调用失败" in out, out)
    check("输入 exit 后退出循环", "已退出终端模式" in out, out)

    # quit / EOF（Ctrl+D）也要能退出
    for token in ("quit", None):
        eng2 = FakeEngine()
        seq = iter([token]) if token else iter([])

        def fake_input(_prompt="", _seq=seq):
            try:
                return next(_seq)
            except StopIteration:
                raise EOFError

        builtins.input = fake_input
        try:
            capture(run_terminal, eng2)
        finally:
            builtins.input = original_input
        check(f"{'输入 quit' if token else '遇到 EOF(Ctrl+D)'} 也能退出",
              eng2.calls == [], str(eng2.calls))


if __name__ == "__main__":
    print("=" * 60)
    print("离线验证：TerminalReporter 与终端模式（不消耗 token）")
    print("=" * 60)
    test_abstract()
    test_terminal_reporter()
    test_engine_notifies()
    test_run_terminal()
    print("\n" + "=" * 60)
    print(f"结果：通过 {_passed} 项，失败 {_failed} 项")
    print("=" * 60)
    sys.exit(0 if _failed == 0 else 1)
