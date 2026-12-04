"""大作业第四部分"自己设计的任务场景"对应的离线演示剧本。
程序会自动改用 DeepSeek 联网模型，由模型自主规划，不再走剧本。
"""
from internal.provider.scripted_provider import ScriptedProvider

ROLE_TOOL = "tool"


def _tool_outputs(messages):
    return [m.content for m in messages if m.role == ROLE_TOOL]


def _last_is_error(messages):
    outputs = _tool_outputs(messages)
    if not outputs:
        return False
    last = outputs[-1]
    return ("Error" in last) or ("执行报错" in last) or ("[工具执行失败" in last)


def make_summary(messages):
    """汇总内容完全由 read_file 的真实返回值拼出，不编造任何一行日志。"""
    outputs = _tool_outputs(messages)[-3:]
    blocks = [o.strip() for o in outputs]
    pass_cnt = sum(1 for b in blocks if "[status] PASS" in b)
    fail_cnt = sum(1 for b in blocks if "[status] FAIL" in b)
    body = "\n\n".join(f"----- 日志 {i} -----\n{b}" for i, b in enumerate(blocks, 1))
    return (
        "《实验一 · 学生运行日志汇总》\n"
        "生成者：TinyClaw（同一轮并发读取 a.txt / b.txt / c.txt 后自动汇总）\n"
        + "=" * 46 + "\n"
        + body + "\n"
        + "=" * 46 + "\n"
        + f"合计 {len(blocks)} 份日志：PASS {pass_cnt} 份，FAIL {fail_cnt} 份。\n"
        + "说明：以上全部来自 read_file 工具的真实返回值，未做任何推测或补写。\n"
    )


def _verify_or_finish(messages):
    """脚本执行失败时：不重复同一条命令，改用只读工具核对文件真实内容。"""
    if _last_is_error(messages):
        return [{"name": "read_file", "arguments": {"path": "config.ini"}}]
    return []


def _step5_content(messages):
    if _last_is_error(messages):
        return ("[思考] bash 执行脚本失败了，错误信息已由 Registry 回传给我。"
                "我不重复同一条命令，改用 read_file 直接核对 config.ini 的真实内容。")
    return ("已把 config.ini 的 debug 改为 false，并用 bash 运行 check.py "
            "验证通过。写操作全部由调度器按顺序串行执行，避免了边写边读。")


def _final_after_fallback(messages):
    last = _tool_outputs(messages)[-1] if _tool_outputs(messages) else ""
    ok = "debug = false" in last
    return ("脚本执行环境异常，我按错误提示改用 read_file 核对，"
            + ("确认 config.ini 已正确改为 debug = false，修改生效。"
               if ok else "但未能确认修改生效，建议人工复核该文件。")
            + " 整个过程没有因为工具报错而退出。")


SCENARIOS = {
    "summary": {
        "keywords": ["汇总", "summary", "a.txt", "三份", "日志"],
        "steps": [
            {
                "phase": "plan",
                "content": (
                    "① 需要读取 a.txt、b.txt、c.txt 三份学生运行日志；需要写入 summary.txt。\n"
                    "② 顺序：先读三份日志 → 拿到全部内容后再汇总写入 → 最后向助教汇报。"
                    "写入依赖读取结果，两步有依赖，必须分两轮。\n"
                    "③ 三个 read_file 彼此独立，可以在同一轮一起发出，由引擎并发执行；"
                    "write_file 涉及写，必须单独一轮串行执行。\n"
                    "④ 风险：若某个文件不存在会收到错误信息，应换路径重试；"
                    "绝不能凭空猜测文件内容。汇总内容必须逐字来自工具返回值。"
                ),
            },
            {
                "phase": "action",
                "content": ("[思考] 三份日志互不依赖，按计划我在同一轮一次性发出 3 个 "
                            "read_file 调用，交给调度器并发执行以节省时间。"),
                "tool_calls": [
                    {"name": "read_file", "arguments": {"path": "a.txt"}},
                    {"name": "read_file", "arguments": {"path": "b.txt"}},
                    {"name": "read_file", "arguments": {"path": "c.txt"}},
                ],
            },
            {
                "phase": "action",
                "content": ("[思考] 三份日志已全部读回，现在依据真实返回值生成汇总，"
                            "写入 workspace/summary.txt。写操作必须串行，本轮只发这一个调用。"),
                "tool_calls": [
                    {"name": "write_file",
                     "arguments": lambda msgs: {"path": "summary.txt",
                                               "content": make_summary(msgs)}},
                ],
            },
            {
                "phase": "action",
                "content": ("已完成：a.txt、b.txt、c.txt 由同一轮的 3 个只读调用"
                            "并发读取，汇总结果已写入 workspace/summary.txt；"
                            "汇总内容全部来自工具返回的真实文本，未做任何推测。"
                            "并发轮与串行轮的耗时对比见上方 [Scheduler] 日志。"),
            },
        ],
    },
    "config": {
        "keywords": ["config", "debug", "配置", "check.py"],
        "steps": [
            {
                "phase": "plan",
                "content": (
                    "① 需要读取 config.ini 与 check.py；需要修改 config.ini。\n"
                    "② 顺序：先并发读两个文件看清现状 → 用 edit_file 把 debug = true "
                    "改成 debug = false → 运行 check.py 验证 → 汇报。\n"
                    "③ 两个 read_file 相互独立，可同一轮并发；后续 edit_file 与 bash "
                    "都是写操作，必须各自单独一轮、按顺序串行。\n"
                    "④ 风险：edit_file 的 old_text 必须与原文件完全一致才能唯一命中；"
                    "bash 失败时读错误信息并改用只读方式核对，不要重复撞墙。"
                ),
            },
            {
                "phase": "action",
                "content": ("[思考] 先看清现状：config.ini 和 check.py 互不依赖，"
                            "同一轮并发读取这两个文件。"),
                "tool_calls": [
                    {"name": "read_file", "arguments": {"path": "config.ini"}},
                    {"name": "read_file", "arguments": {"path": "check.py"}},
                ],
            },
            {
                "phase": "action",
                "content": ("[思考] 已确认原文件里是 debug = true，用 edit_file 做局部替换，"
                            "避免整文件重写。本轮含写操作，调度器会串行执行。"),
                "tool_calls": [
                    {"name": "edit_file",
                     "arguments": {"path": "config.ini",
                                   "old_text": "debug = true",
                                   "new_text": "debug = false"}},
                ],
            },
            {
                "phase": "action",
                "content": "[思考] 配置已改好，运行 check.py 检查程序能否跑通。bash 属于涉写工具，本轮串行。",
                "tool_calls": [
                    {"name": "bash", "arguments": {"command": "python check.py"}},
                ],
            },
            {
                "phase": "action",
                "content": _step5_content,
                "tool_calls": _verify_or_finish,
            },
            {
                "phase": "action",
                "content": _final_after_fallback,
            },
        ],
    },
    "default": {
        "keywords": [],
        "steps": [
            {
                "phase": "plan",
                "content": ("① 这是一句一般性问题，不需要读写文件。\n"
                            "② 直接给出回答即可。\n③ 无并发需求。\n④ 无风险。"),
            },
            {
                "phase": "action",
                "content": ("我收到了你的问题。当前处于离线剧本回放模式，"
                            "可以试试这两句：『读取 a.txt、b.txt、c.txt，把内容汇总后写进 summary.txt』"
                            "或『把 config.ini 里的 debug 改成 false，然后运行 check.py 确认配置生效』。"),
            },
        ],
    },
}


def build_scripted_provider() -> ScriptedProvider:
    return ScriptedProvider(SCENARIOS)
