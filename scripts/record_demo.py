"""一键复现离线剧本对照日志（确定性、可逐字复现）。
每次运行前都会把 workspace/ 还原成初始内容，保证日志可重复复现。
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "workspace"
LOGS = ROOT / "logs"

SEED = {
    "a.txt": (
        "[student_id] 2508001\n"
        "[lab] 实验一：Python 基础\n"
        "[run] 2026-11-02 09:14\n"
        "[status] PASS\n"
        "[detail] 5 个测试用例全部通过，耗时 0.42s\n"
        "[comment] 无异常，代码结构清晰\n"
    ),
    "b.txt": (
        "[student_id] 2508002\n"
        "[lab] 实验一：Python 基础\n"
        "[run] 2026-11-02 09:31\n"
        "[status] FAIL\n"
        "[detail] 测试用例 3 失败：ZeroDivisionError at line 17\n"
        "[comment] 需补做分母为 0 的边界判断后重新提交\n"
    ),
    "c.txt": (
        "[student_id] 2508003\n"
        "[lab] 实验一：Python 基础\n"
        "[run] 2026-11-02 10:05\n"
        "[status] PASS\n"
        "[detail] 5 个测试用例全部通过，耗时 0.51s\n"
        "[comment] 命名规范，注释完整\n"
    ),
    "config.ini": (
        "[app]\nname = tiny-claw-ta\ndebug = true\nmax_retry = 3\n\n"
        "[report]\nterm = 2026-2027-1\ncourse = AI-agent-basics\n"
    ),
}

PROMPT_A = "读取 a.txt、b.txt、c.txt，把内容汇总后写进 summary.txt"
PROMPT_B = "把 config.ini 里的 debug 改成 false，然后运行 check.py 确认配置生效"


def reset_workspace():
    WORK.mkdir(parents=True, exist_ok=True)
    for name, content in SEED.items():
        (WORK / name).write_text(content, encoding="utf-8")
    generated = WORK / "summary.txt"
    if generated.exists():
        generated.unlink()


def build_env():
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    # 教学演示：给只读操作加一点模拟 IO 延迟，让并发/串行的耗时差异可见
    env["TINYCLAW_READ_DELAY"] = "0.3"
    # 保证录制走离线剧本，日志稳定可复现；联网运行时请去掉这一行
    env.pop("DEEPSEEK_API_KEY", None)
    # 让 bash 工具里的 `python` 指向当前解释器
    py_dir = str(Path(sys.executable).parent)
    env["PATH"] = py_dir + os.pathsep + env.get("PATH", "")
    return env


def run(args, stdin_text, out_name):
    cmd = [sys.executable, "-m", "cmd.claw.main"] + args
    proc = subprocess.run(
        cmd, cwd=str(ROOT), input=stdin_text,
        text=True, encoding="utf-8", errors="replace",
        capture_output=True, env=build_env(), timeout=180,
    )
    text = proc.stdout
    if proc.stderr.strip():
        text += "\n[stderr]\n" + proc.stderr
    (LOGS / out_name).write_text(text, encoding="utf-8")
    return text, proc.returncode


def run_script(script_rel, out_name):
    """跑一个独立脚本并保存它的标准输出。"""
    proc = subprocess.run(
        [sys.executable, str(ROOT / script_rel)], cwd=str(ROOT),
        text=True, encoding="utf-8", errors="replace",
        capture_output=True, env=build_env(), timeout=120,
    )
    text = proc.stdout
    if proc.stderr.strip():
        text += "\n[stderr]\n" + proc.stderr
    (LOGS / out_name).write_text(text, encoding="utf-8")
    return text, proc.returncode


def main():
    LOGS.mkdir(parents=True, exist_ok=True)

    reset_workspace()
    t1, rc1 = run(["--demo", "--once", PROMPT_A], "", "run1_summary.txt")

    reset_workspace()
    t2, rc2 = run(["--demo", "--once", PROMPT_B], "", "run2_config.txt")

    reset_workspace()
    session_input = PROMPT_A + "\n" + PROMPT_B + "\nexit\n"
    t3, rc3 = run(["--demo"], session_input, "terminal_session.txt")

    # 保留 terminal_session 真实生成的 summary.txt 作为成果物，不重置工作区
    t4, rc4 = run_script("scripts/test_error_handling.py", "error_handling.txt")
    # 但把 config.ini 还原成初始值，方便用户随后再独立演示场景 B
    (WORK / "config.ini").write_text(SEED["config.ini"], encoding="utf-8")

    merged = (
        "=" * 24 + " 运行一：并发读取 + 写文件 " + "=" * 24 + "\n" + t1
        + "\n\n" + "=" * 24 + " 运行二：配置修改与脚本校验 " + "=" * 24 + "\n" + t2
        + "\n\n" + "=" * 24 + " 附：Registry 异常兜底验证 " + "=" * 24 + "\n" + t4
    )
    (LOGS / "run_log.txt").write_text(merged, encoding="utf-8")

    for name, text, rc in (
        ("run1_summary.txt", t1, rc1),
        ("run2_config.txt", t2, rc2),
        ("terminal_session.txt", t3, rc3),
    ):
        parallel = text.count("判定【并发】")
        serial = text.count("判定【串行】")
        print(f"{name}: exit={rc} 并发轮={parallel} 串行轮={serial} 行数={len(text.splitlines())}")
    print(f"error_handling.txt: exit={rc4} 行数={len(t4.splitlines())}")
    print("日志目录：", LOGS)


if __name__ == "__main__":
    main()
