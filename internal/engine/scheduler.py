"""只读并发 / 涉写串行 调度器（大作业任务 4）。
与历史消息一一对应，不会出现 OpenAI/DeepSeek 协议报错。

第 9 章：工具真正执行的位置在这里，因此 on_tool_call / on_tool_result
两个汇报时机也在这里触发 —— 无论并发还是串行，每次调用都恰好报一次。
"""
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor

from internal.engine.reporter import Reporter
from internal.schema.message import ToolCall, ToolResult
from internal.tools.registry import Registry

log = logging.getLogger(__name__)
# 与 loop.py 一致：汇报交给 Reporter 之后，日志默认只在出错时输出
log.setLevel(getattr(logging, os.getenv("TINYCLAW_ENGINE_LOG", "ERROR").upper(),
                     logging.ERROR))

MODE_PARALLEL = "并发"
MODE_SERIAL = "串行"
MODE_SINGLE = "单调用"

# 汇报给用户看的工具输出上限：太长的输出（比如读一整个文件）只取前 200 字
REPORT_RESULT_LIMIT = 200


def _safe_report(func, *args):
    """汇报失败不能影响工具执行本身（比如飞书接口超时）。"""
    try:
        func(*args)
    except Exception as e:  # noqa: BLE001 - 旁路调用，出错只记录
        log.warning("[Scheduler] 汇报员调用失败（不影响任务）：%s", e)


class ToolScheduler:
    def __init__(self, registry: Registry, max_workers: int = 4):
        self.registry = registry
        self.max_workers = max_workers
        # 记录最近一轮的调度信息，方便终端日志与实验报告引用
        self.last_mode = MODE_SINGLE
        self.last_elapsed = 0.0
        self.last_serial_estimate = 0.0

    def _timed(self, call: ToolCall, reporter: Reporter | None = None
               ) -> tuple[ToolResult, float]:
        """执行一次调用并计时，用于给出"若串行需多久"的对比数据。

        同时在这里完成第 9 章的两次汇报：
            执行前 -> reporter.on_tool_call(工具名, 参数)
            执行后 -> reporter.on_tool_result(工具名, 截断后的输出, 是否出错)
        """
        # 汇报员要的是"原始 JSON 字符串"形式的参数，和模型给出的一致
        args_text = call.arguments if isinstance(call.arguments, str) \
            else json.dumps(call.arguments, ensure_ascii=False)
        if reporter is not None:
            _safe_report(reporter.on_tool_call, call.name, args_text)

        t0 = time.perf_counter()
        result = self.registry.execute(call)
        elapsed = time.perf_counter() - t0

        if reporter is not None:
            # 输出可能很长 -> 只取前 200 个字符，避免刷屏
            display_output = result.output
            if len(display_output) > REPORT_RESULT_LIMIT:
                display_output = display_output[:REPORT_RESULT_LIMIT] + "... (已截断)"
            _safe_report(reporter.on_tool_result,
                         call.name, display_output, result.is_error)
        return result, elapsed

    def _decide(self, calls: list[ToolCall]) -> str:
        """核心判定：含写 -> 串行；全只读且多个 -> 并发。"""
        flags = [self.registry.is_read_only(c.name) for c in calls]
        contains_write = not all(flags)
        if contains_write:
            return MODE_SERIAL
        if len(calls) > 1:
            return MODE_PARALLEL
        return MODE_SINGLE

    def run(self, calls: list[ToolCall],
            reporter: Reporter | None = None) -> list[ToolResult]:
        mode = self._decide(calls)
        self.last_mode = mode

        read_cnt = sum(1 for c in calls if self.registry.is_read_only(c.name))
        write_cnt = len(calls) - read_cnt
        log.info("[Scheduler] 本轮 %d 个调用（只读 %d / 涉写 %d）=> 判定【%s】",
                 len(calls), read_cnt, write_cnt, mode)
        for i, call in enumerate(calls, 1):
            kind = "只读" if self.registry.is_read_only(call.name) else "涉写"
            args_text = str(call.arguments)
            if len(args_text) > 120:
                args_text = args_text[:120] + " ...(参数过长，日志中省略)"
            log.info("            %d) %-10s [%s] args=%s", i, call.name, kind, args_text)

        t0 = time.perf_counter()
        if mode == MODE_PARALLEL:
            workers = min(len(calls), self.max_workers)
            log.info("[Scheduler] 全是只读操作，启动 ThreadPoolExecutor(max_workers=%d)", workers)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                # 按原顺序提交，也按原顺序取结果 —— 顺序不能乱
                futures = [pool.submit(self._timed, c, reporter) for c in calls]
                pairs = [f.result() for f in futures]
        else:
            if mode == MODE_SERIAL:
                log.info("[Scheduler] 检测到写操作，按模型给出的顺序逐个执行（禁止并发）")
            pairs = [self._timed(c, reporter) for c in calls]

        elapsed = time.perf_counter() - t0
        self.last_elapsed = elapsed
        # 各调用单独耗时之和 = 若改为逐个执行所需的总时间
        self.last_serial_estimate = sum(t for _, t in pairs)
        results = [r for r, _ in pairs]

        if mode == MODE_PARALLEL:
            log.info("[Scheduler] 并发完成：实际 %.3fs，若逐个执行约需 %.3fs",
                     elapsed, self.last_serial_estimate)
        else:
            log.info("[Scheduler] %s完成：耗时 %.3fs", mode, elapsed)

        return results
