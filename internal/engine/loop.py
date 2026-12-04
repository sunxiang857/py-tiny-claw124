"""
Phase 1  慢思考 / 规划：一次性分析任务、制定计划，此阶段**不挂载任何工具**，
         模型无法调用工具，只能输出计划（谋）。
Phase 2  ReAct 循环：挂载工具，按"思考 -> 行动 -> 观察"不断迭代，
         直到模型不再请求工具，给出最终回答（动）。

第 9 章：引擎不再直接 print，而是在 4 个关键时刻通知汇报员 Reporter：
    Phase 1 慢思考开始      -> on_thinking()
    Phase 2 模型给出文字    -> on_message()
    Phase 3 工具执行前/后   -> on_tool_call() / on_tool_result()
发到飞书还是打印到终端，由 Reporter 的实现决定，引擎一行不用改。
"""
import logging
import os

from internal.engine.reporter import Reporter
from internal.engine.scheduler import ToolScheduler
from internal.provider.interface import LLMProvider
from internal.schema.message import (
    Message,
    ROLE_SYSTEM,
    ROLE_TOOL,
    ROLE_USER,
)
from internal.tools.registry import Registry

log = logging.getLogger(__name__)
# 引擎的汇报已经交给 Reporter，日志只在排错时才需要。
# 默认只输出 ERROR，避免终端模式里日志和汇报员的输出混在一起；
# 想恢复完整日志：设置环境变量 TINYCLAW_ENGINE_LOG=INFO
log.setLevel(getattr(logging, os.getenv("TINYCLAW_ENGINE_LOG", "ERROR").upper(),
                     logging.ERROR))

SYSTEM_PROMPT = """你是 TinyClaw，一个在终端里运行的微型编程智能体，服务于课程助教的文件工作。
当前工作目录是 workspace，所有文件路径都相对于该目录。
工作准则：
1. 说到做到：所有结论必须来自 read_file / bash 等工具的真实返回值，绝不凭空编造文件内容。
2. 需要读取多个文件时，在同一轮里一次性发出多个工具调用，引擎会并发执行以节省时间。
3. write_file / edit_file / bash 属于写操作，引擎会严格按你给出的顺序串行执行，
   因此请先读后写，不要把有依赖关系的调用放在同一轮。
4. 工具失败时会收到错误信息，请分析原因并自行纠正（换路径、改参数），不要直接放弃。
5. 任务完成后直接给出简洁的最终回答，不要再调用工具。"""

PLANNING_PROMPT = """【慢思考阶段】现在只做分析与规划，不要调用任何工具，也不要执行任何操作。
请按下面四点输出一份简洁的执行计划：
① 需要读取/写入哪些文件；
② 步骤的先后顺序，以及哪些步骤之间有依赖；
③ 哪些调用彼此独立、可以在同一轮并发执行；
④ 可能出错的地方与应对办法。"""


def _safe_call(func, *args):
    """调用汇报员的方法，且不让汇报失败反过来搞崩引擎。

    汇报只是"旁路"：飞书接口超时、终端打印编码出错，都不应该让整个任务失败。
    """
    try:
        func(*args)
    except Exception as e:  # noqa: BLE001 - 汇报失败只记录，不影响主流程
        log.warning("[Engine] 汇报员调用失败（不影响任务）：%s", e)


class AgentEngine:
    def __init__(
        self,
        llm_provider: LLMProvider,
        registry: Registry,
        work_dir: str = ".",
        enable_thinking: bool = True,
        max_turns: int = 8,
        scheduler: ToolScheduler | None = None,
    ):
        self.llm = llm_provider
        self.registry = registry
        self.work_dir = work_dir
        self.enable_thinking = enable_thinking
        self.max_turns = max_turns
        self.scheduler = scheduler or ToolScheduler(registry)
        self.history: list[Message] = []

    def run(self, prompt: str, reporter: Reporter | None = None) -> str:
        """跑完一个完整任务，返回最终回答。异常一律内部消化，绝不向上崩掉终端。

        reporter: 汇报员。传 None 表示不需要汇报；传 TerminalReporter 就打印到终端，
                  传 FeishuReporter 就发到飞书。引擎只负责"在对的时刻通知它"。
        """
        # 每句话都是一次独立任务，历史从干净的 system + user 开始
        self.history = [
            Message(role=ROLE_SYSTEM, content=SYSTEM_PROMPT),
            Message(role=ROLE_USER, content=prompt),
        ]
        log.info("========== 新任务开始 ==========")
        log.info("👤 用户：%s", prompt)

        # ---------------- Phase 1：慢思考（仅一次，且不提供工具）----------------
        if self.enable_thinking:
            # ① 关键时刻 1：开始慢思考 -> 告诉用户"我在想，别着急"
            if reporter is not None:
                _safe_call(reporter.on_thinking)
            log.info("---------- Phase 1 慢思考 / 规划（available_tools=None）----------")
            planning_history = self.history + [
                Message(role=ROLE_USER, content=PLANNING_PROMPT)
            ]
            try:
                plan_msg = self.llm.generate(planning_history, available_tools=None)
            except Exception as e:  # noqa: BLE001 - 规划失败不能让整个程序退出
                log.warning("[Engine] 规划阶段模型调用失败：%s（跳过规划，直接执行）", e)
                plan_msg = None

            if plan_msg is not None:
                plan = (plan_msg.content or "").strip() or "（模型未输出规划，直接进入执行阶段）"
                log.info("[计划]\n%s", plan)
                if plan_msg.reasoning_content:
                    log.info("[内部推理] %s", plan_msg.reasoning_content)
                # 用 user 角色回注计划，避免"连续两条 assistant 消息"在部分
                # OpenAI 兼容服务上被拒绝；内容上明确标注这是规划阶段的结论。
                self.history.append(
                    Message(role=ROLE_USER, content="【规划阶段结论，请据此执行】\n" + plan)
                )
        else:
            log.info("---------- Phase 1 已关闭（--no-thinking）----------")

        # ---------------- Phase 2：ReAct 循环 ----------------
        available_tools = self.registry.get_available_tools()
        log.info("---------- Phase 2 ReAct 循环（思考 → 行动 → 观察）----------")
        final_answer = ""

        for turn in range(1, self.max_turns + 1):
            log.info("========== Turn %d ==========", turn)

            # 思考：向模型要下一步决策
            try:
                action = self.llm.generate(self.history, available_tools=available_tools)
            except Exception as e:  # noqa: BLE001 - 出错不崩溃：把错误交给模型自纠错
                # 用 error 级：Key 失效 / 断网这类问题必须让用户看见，不能被日志级别吞掉
                log.error("[Engine] 模型调用异常：%s；作为观察回传，让模型自行纠正", e)
                self.history.append(
                    Message(role=ROLE_USER,
                            content=f"[系统错误] 上一次模型调用失败：{e}。请换一种方式继续。")
                )
                continue

            self.history.append(action)
            if action.reasoning_content:
                log.info("[内部推理] %s", action.reasoning_content)
            if action.content:
                label = "[思考]" if action.tool_calls else "[最终回答]"
                log.info("%s %s", label, action.content)
                # ② 关键时刻 2：模型给出文字（中间说明或最终回答）-> 交给汇报员
                if reporter is not None:
                    _safe_call(reporter.on_message, action.content)

            # 终止条件：模型不再请求工具，说明已给出最终回答
            if not action.tool_calls:
                final_answer = action.content
                log.info("[Engine] 模型未再请求工具，任务完成。")
                break

            # 行动：交给调度器决定并发还是串行
            log.info("[行动] 模型请求 %d 个工具调用", len(action.tool_calls))
            # ③④ 关键时刻 3、4（执行前 on_tool_call / 执行后 on_tool_result）
            #    由调度器在真正执行每个工具的前后回调，顺序与并发都天然正确。
            results = self.scheduler.run(action.tool_calls, reporter=reporter)

            # 观察：按调用顺序把结果写回历史，tool_call_id 一一对应
            for result in results:
                preview = result.output.replace("\r\n", "\n")
                if len(preview) > 400:
                    preview = preview[:400] + " ...(日志省略)"
                tag = "[观察-错误]" if result.is_error else "[观察]"
                log.info("%s %s -> %s", tag, result.tool_call_id, preview)
                content = ("[工具执行失败，请自行纠正] " + result.output) \
                    if result.is_error else result.output
                self.history.append(
                    Message(role=ROLE_TOOL, content=content,
                            tool_call_id=result.tool_call_id)
                )
        else:
            final_answer = f"（已达到最大轮数 {self.max_turns}，为安全起见停止。）"
            log.error("[Engine] %s", final_answer)
            # 这条兜底提示也要汇报出去，否则用户会以为程序卡死了
            if reporter is not None:
                _safe_call(reporter.on_message, final_answer)

        return final_answer
