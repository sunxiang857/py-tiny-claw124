"""一键录制「真实联网」运行日志（DeepSeek / OpenAI 兼容协议）。

前提：项目根目录 .env 里有有效的 DEEPSEEK_API_KEY。
与 record_demo.py 的区别：不加 --demo，慢思考规划与每一步工具调用
全部由模型自主决定，日志反映真实 LLM 行为。

输出：
  logs/online_run1.txt              场景 A：并发读取 + 写文件（完整输出）
  logs/online_run2.txt              场景 B：配置修改 + 脚本校验（完整输出）
  logs/online_terminal_session.txt  两句输入 + exit 的完整终端会话
  logs/online_run_log.txt           上面三份的合并版，便于粘贴进报告

注意：真实模型输出有随机性，每次录制的措辞、轮数会略有不同；
      可复现的确定性对照日志请用 record_demo.py（离线剧本）。
"""
import os
import subprocess
import sys
from pathlib import Path

from record_demo import PROMPT_A, PROMPT_B, reset_workspace

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "logs"


def build_env():
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    # 教学演示：放大只读并发 / 串行的耗时差异
    env["TINYCLAW_READ_DELAY"] = "0.3"
    # 故意清掉继承来的系统变量，逼程序从项目 .env 读 Key，
    # 顺便验证「.env 优先于系统环境变量」这条规则真的生效
    env.pop("DEEPSEEK_API_KEY", None)
    return env


def run(args, stdin_text, out_name):
    cmd = [sys.executable, "-m", "cmd.claw.main"] + args
    proc = subprocess.run(
        cmd, cwd=str(ROOT), input=stdin_text,
        text=True, encoding="utf-8", errors="replace",
        capture_output=True, env=build_env(), timeout=300,
    )
    text = proc.stdout
    if proc.stderr.strip():
        text += "\n[stderr]\n" + proc.stderr
    (LOGS / out_name).write_text(text, encoding="utf-8")
    return text, proc.returncode


def main():
    LOGS.mkdir(parents=True, exist_ok=True)

    reset_workspace()
    t1, rc1 = run(["--once", PROMPT_A], "", "online_run1.txt")

    reset_workspace()
    t2, rc2 = run(["--once", PROMPT_B], "", "online_run2.txt")

    reset_workspace()
    session_input = PROMPT_A + "\n" + PROMPT_B + "\nexit\n"
    t3, rc3 = run([], session_input, "online_terminal_session.txt")

    merged = (
        "=" * 24 + " 真实联网运行一：并发读取 + 写文件 " + "=" * 24 + "\n" + t1
        + "\n\n" + "=" * 24 + " 真实联网运行二：配置修改与脚本校验 " + "=" * 24 + "\n" + t2
        + "\n\n" + "=" * 24 + " 真实联网完整终端会话 " + "=" * 24 + "\n" + t3
    )
    (LOGS / "online_run_log.txt").write_text(merged, encoding="utf-8")

    for name, text, rc in (
        ("online_run1.txt", t1, rc1),
        ("online_run2.txt", t2, rc2),
        ("online_terminal_session.txt", t3, rc3),
    ):
        print(f"{name}: exit={rc} 并发轮={text.count('判定【并发】')} "
              f"串行轮={text.count('判定【串行】')} 行数={len(text.splitlines())}")

    # 把工作区还原，方便随后继续独立演示
    reset_workspace()
    print("日志目录：", LOGS)


if __name__ == "__main__":
    main()
