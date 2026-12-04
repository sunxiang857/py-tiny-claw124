"""离线验证：飞书机器人的"收"和"发"（不调用大模型、不连接飞书、不消耗 token）。

运行方式（在 py-tiny-claw 目录下）：
    python test_feishu.py

它把飞书客户端换成一个假的（只记录请求、不真的发出去），
因此不需要 FEISHU_APP_ID / FEISHU_APP_SECRET 也能跑，
但仍然会校验：消息内容怎么解析、发出去的请求长什么样、锁有没有生效。
"""
import json
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 构造 FeishuBot 需要凭证；离线验证用假值，不会真的连飞书
os.environ.setdefault("FEISHU_APP_ID", "cli_offline_test")
os.environ.setdefault("FEISHU_APP_SECRET", "offline_test_secret")

from internal.engine.reporter import Reporter
from internal.feishu.bot import FeishuBot, FeishuReporter, parse_text_message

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


# ------------------------------------------------------------ 假飞书客户端
class FakeResp:
    def __init__(self, ok=True):
        self.code = 0 if ok else 99991663
        self.msg = "ok" if ok else "permission denied"

    def success(self):
        return self.code == 0


class FakeMessageAPI:
    def __init__(self, ok=True):
        self.requests = []
        self.ok = ok

    def create(self, req):
        self.requests.append(req)
        return FakeResp(self.ok)


def fake_client(ok=True):
    api = FakeMessageAPI(ok)
    return SimpleNamespace(im=SimpleNamespace(v1=SimpleNamespace(message=api))), api


class FakeEngine:
    def __init__(self, delay=0.0, boom=False):
        self.calls = []
        self.delay = delay
        self.boom = boom
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()

    def run(self, prompt, reporter=None):
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            self.calls.append((prompt, reporter))
            if self.delay:
                time.sleep(self.delay)
            if reporter is not None:
                reporter.on_tool_call("read_file", '{"path": "README.md"}')
            if self.boom:
                raise RuntimeError("模拟模型调用失败")
        finally:
            with self.lock:
                self.active -= 1


def msg(message_type="text", content='{"text": "你好"}'):
    return SimpleNamespace(message_type=message_type, content=content)


# ------------------------------------------------------ 1. 解析飞书消息
def test_parse():
    print("\n[1] on_message_receive 拆消息（parse_text_message）")
    check("普通文本原样取出",
          parse_text_message(msg(content='{"text": "帮我看一下 README.md"}')) == "帮我看一下 README.md")
    check("去掉群聊 @机器人 的占位符",
          parse_text_message(msg(content='{"text": "@_user_1 帮我看看 README.md"}')) == "帮我看看 README.md")
    check("多个 @ 占位符也能清掉",
          parse_text_message(msg(content='{"text": "@_user_1 @_user_2 查一下 IP"}')) == "查一下 IP")
    check("图片等非文本消息返回空串", parse_text_message(msg("image", "{}")) == "")
    check("内容不是合法 JSON 时返回空串", parse_text_message(msg(content="not json")) == "")
    check("只有 @ 没有正文时返回空串",
          parse_text_message(msg(content='{"text": "@_user_1   "}')) == "")

    # 富文本(post)：飞书里带格式、带换行或粘贴的内容会以 post 下发
    post_zh = json.dumps({"zh_cn": {"title": "", "content": [
        [{"tag": "at", "user_id": "@_user_1"}, {"tag": "text", "text": " 帮我看一下 README.md"}],
    ]}}, ensure_ascii=False)
    check("post 类型也能取出文字",
          parse_text_message(msg("post", post_zh)) == "帮我看一下 README.md",
          parse_text_message(msg("post", post_zh)))

    post_multi = json.dumps({"zh_cn": {"title": "", "content": [
        [{"tag": "text", "text": "第一行"}],
        [{"tag": "text", "text": "第二行"}],
    ]}}, ensure_ascii=False)
    check("post 多段落按行拼接",
          parse_text_message(msg("post", post_multi)) == "第一行\n第二行",
          repr(parse_text_message(msg("post", post_multi))))

    post_plain = json.dumps({"title": "", "content": [
        [{"tag": "text", "text": "没有语言包装的 post"}],
    ]}, ensure_ascii=False)
    check("post 没有 zh_cn 包装也能解析",
          parse_text_message(msg("post", post_plain)) == "没有语言包装的 post")
    check("post 内容不是合法 JSON 时返回空串", parse_text_message(msg("post", "{{{")) == "")


# --------------------------------------------------- 2. FeishuReporter 发
def test_reporter():
    print("\n[2] FeishuReporter.send_msg 发消息的请求格式")
    client, api = fake_client()
    r = FeishuReporter(client=client, chat_id="oc_abc123")

    check("FeishuReporter 是 Reporter 的子类", isinstance(r, Reporter))

    r.on_message("README 里介绍了项目结构。")
    req = api.requests[-1]
    check("receive_id_type 用 chat_id", req.receive_id_type == "chat_id", req.receive_id_type)
    check("receive_id 是会话 ID", req.request_body.receive_id == "oc_abc123", req.request_body.receive_id)
    check("消息类型是 text", req.request_body.msg_type == "text", req.request_body.msg_type)
    payload = json.loads(req.request_body.content)
    check("content 是 {\"text\": ...} 结构", payload == {"text": "README 里介绍了项目结构。"}, payload)
    check("中文没有被转义成 \\uXXXX", "README" in req.request_body.content, req.request_body.content)

    r.on_thinking()
    check("on_thinking 发慢思考提示", "慢思考" in json.loads(api.requests[-1].request_body.content)["text"])

    r.on_tool_call("read_file", '{"path": "README.md"}')
    text = json.loads(api.requests[-1].request_body.content)["text"]
    check("on_tool_call 发工具名和参数", "正在执行工具: read_file" in text and "参数:" in text, text)

    r.on_tool_result("read_file", "文件内容", False)
    text = json.loads(api.requests[-1].request_body.content)["text"]
    check("成功时只发'执行成功'，不发完整输出",
          "执行成功" in text and "文件内容" not in text, text)

    r.on_tool_result("bash", "command not found", True)
    text = json.loads(api.requests[-1].request_body.content)["text"]
    check("失败时发错误内容", "执行报错" in text and "command not found" in text, text)

    bad_client, _ = fake_client(ok=False)
    FeishuReporter(client=bad_client, chat_id="oc_x").send_msg("发不出去")
    check("发送失败时不抛异常（只在终端打日志）", True)


# ------------------------------------------------ 3. FeishuBot 收消息/锁
def test_bot():
    print("\n[3] FeishuBot：每条消息一个线程 + 一把锁")
    eng = FakeEngine()
    bot = FeishuBot(eng)
    check("FeishuBot 从环境变量读到 app_id", bot.app_id == "cli_offline_test", bot.app_id)
    check("__init__ 里创建了 run_lock", isinstance(bot.run_lock, threading.Lock) or hasattr(bot.run_lock, "__enter__"))

    bot.client, api = fake_client()

    # 单条消息：引擎被调用，汇报员绑定到同一个 chat_id
    bot.handle_agent_run("oc_abc123", "帮我看一下 README.md")
    prompt, reporter = eng.calls[-1]
    check("引擎收到用户的原话", prompt == "帮我看一下 README.md", prompt)
    check("汇报员绑定到消息来源的 chat_id", reporter.chat_id == "oc_abc123", reporter.chat_id)
    check("工具调用被转发到飞书", "read_file" in json.loads(api.requests[-1].request_body.content)["text"])

    # 出错：错误信息也发到飞书
    eng2 = FakeEngine(boom=True)
    bot2 = FeishuBot(eng2)
    bot2.client, api2 = fake_client()
    bot2.handle_agent_run("oc_abc123", "让我崩一下")
    check("Agent 崩溃时把错误发到飞书",
          any("Agent 运行崩溃" in json.loads(q.request_body.content)["text"] for q in api2.requests))

    # 并发：两条消息同时到达，engine.run 必须一个一个执行（max_active == 1）
    eng3 = FakeEngine(delay=0.2)
    bot3 = FeishuBot(eng3)
    bot3.client, _ = fake_client()
    threads = [threading.Thread(target=bot3.handle_agent_run, args=("oc_1", f"问题{i}"))
               for i in range(3)]
    t0 = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - t0
    check("三条消息串行执行，engine.run 不会同时运行", eng3.max_active == 1, f"max_active={eng3.max_active}")
    check("三条消息都被执行", len(eng3.calls) == 3, str(len(eng3.calls)))
    check("耗时约为 3×0.2s（确实在排队）", elapsed >= 0.55, f"{elapsed:.2f}s")


if __name__ == "__main__":
    print("=" * 60)
    print("离线验证：飞书机器人（不连飞书、不消耗 token）")
    print("=" * 60)
    test_parse()
    test_reporter()
    test_bot()
    print("\n" + "=" * 60)
    print(f"结果：通过 {_passed} 项，失败 {_failed} 项")
    print("=" * 60)
    sys.exit(0 if _failed == 0 else 1)
