# cmd/claw/main.py
# 第 9 章：启动飞书机器人服务，把 Agent 接入群聊；
#          或用终端模式在本地直接对话（同一个引擎，只换一个汇报员）。
# 与教材不同：这里用飞书「长连接」(WebSocket) 接收事件，而不是 Webhook HTTP 服务，
# 由本机主动连上飞书开放平台，因此不需要公网 IP / ngrok。
# 运行方式：python cmd/claw/main.py
import logging
import os
import sys
from pathlib import Path

# ---- 启动路径自举：让两种运行方式等价 ------------------------------------
# 模块方式：python -m cmd.claw.main  → sys.path[0] 是项目根目录
# 文件方式：python cmd/claw/main.py  → sys.path[0] 只有 cmd/claw/，需要手动补根目录
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)
# -------------------------------------------------------------------------

from internal.config import load_dotenv
from internal.engine.loop import AgentEngine
from internal.engine.terminal_reporter import new_terminal_reporter
from internal.provider.openai import new_deepseek_provider
from internal.tools.bash import BashTool
from internal.tools.edit_file import EditFileTool
from internal.tools.read_file import ReadFileTool
from internal.tools.registry import new_registry
from internal.tools.write_file import WriteFileTool

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(message)s",
                    datefmt="%Y/%m/%d %H:%M:%S")
# 工具层（registry / 各工具）的挂载类日志，终端模式里不必刷屏
logging.getLogger("claw").setLevel(logging.WARNING)
log = logging.getLogger(__name__)

# 运行模式：
#   "feishu"   —— 启动飞书机器人，在飞书里对话（需要 FEISHU_APP_ID / FEISHU_APP_SECRET）
#   "terminal" —— 不连飞书，直接在终端里输入问题，过程用 TerminalReporter 打印
RUN_MODE = "feishu"
# RUN_MODE = "terminal"


def run_terminal(eng: AgentEngine):
    """终端对话模式：循环读取输入，每句话跑一次引擎，输入 exit 退出。"""
    reporter = new_terminal_reporter()
    print("💻 终端模式已启动，输入你的问题（输入 exit 退出）")
    while True:
        try:
            prompt = input("\n👤 你: ").strip()
        except (EOFError, KeyboardInterrupt):
            # Ctrl+C / Ctrl+D：安静退出，不抛异常
            print("\n👋 已退出终端模式。")
            break
        if prompt in ("exit", "quit"):
            print("👋 已退出终端模式。")
            break
        if prompt == "":
            continue
        # 同一个引擎，换了一个汇报员；出错也不退出，继续问下一个
        try:
            eng.run(prompt, reporter)
        except Exception as e:  # noqa: BLE001 - 单轮失败不能让终端退出
            print(f"❌ Agent 运行崩溃: {e}")


def run_feishu(eng: AgentEngine):
    """飞书模式：通过长连接接收飞书消息，过程用 FeishuReporter 发回飞书。"""
    # 延迟导入：终端模式不需要 lark-oapi，也不该因为没装 SDK 而起不来
    try:
        import lark_oapi as lark
        from internal.feishu.bot import FeishuBot
    except ImportError as e:
        sys.exit(f"飞书模式需要依赖 lark-oapi，请先执行 pip install -r requirements.txt（{e}）")

    bot = FeishuBot(eng)
    ws_client = lark.ws.Client(
        bot.app_id,
        bot.app_secret,
        event_handler=bot.get_event_dispatcher(),
        log_level=lark.LogLevel.INFO,
    )

    log.info("🚀 py-tiny-claw-all 飞书机器人已启动，正在通过长连接接收事件...")
    try:
        ws_client.start()  # 阻塞运行，断线会自动重连
    except Exception as e:  # noqa: BLE001
        sys.exit(f"飞书长连接启动失败: {e}")


def build_engine(work_dir: Path) -> AgentEngine:
    """装配引擎：挂载 4 个工具，工作区锁定在 workspace/，关闭慢思考以节省 token。"""
    registry = new_registry()
    registry.register(ReadFileTool(str(work_dir)))
    registry.register(WriteFileTool(str(work_dir)))
    registry.register(EditFileTool(str(work_dir)))
    registry.register(BashTool(str(work_dir)))

    model = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
    llm_provider = new_deepseek_provider(model)
    log.info("🤖 模型：%s（DeepSeek / OpenAI 兼容协议）", model)

    # 为节省 token 关闭慢思考；想在飞书里看到 "🤔 慢思考" 提示可改为 True
    return AgentEngine(llm_provider, registry, str(work_dir), False)


def main():
    load_dotenv()

    if not os.getenv("DEEPSEEK_API_KEY"):
        sys.exit("请先配置 DEEPSEEK_API_KEY 环境变量（可写在项目根目录 .env 里）")

    work_dir = Path(os.getenv("TINYCLAW_WORKDIR") or (PROJECT_ROOT / "workspace"))
    work_dir.mkdir(exist_ok=True)
    log.info("📂 工作目录：%s", work_dir)

    eng = build_engine(work_dir)

    if RUN_MODE == "terminal":
        run_terminal(eng)
    else:
        run_feishu(eng)


if __name__ == "__main__":
    main()
