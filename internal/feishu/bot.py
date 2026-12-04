"""第 9 章：飞书机器人 —— 接收消息事件，触发 Agent 运行，并把过程回报到会话。

使用飞书官方 Python SDK: lark-oapi。

一条消息的完整旅程：
  1. 用户在飞书发消息（私聊，或群里 @机器人）
  2. 飞书通过长连接把"收到消息"事件推给本机 -> on_message_receive 被调用
  3. on_message_receive 取出文字，开一个后台线程跑 handle_agent_run
  4. handle_agent_run 调用 engine.run(prompt, reporter)，Agent 开始干活
  5. 引擎每到关键节点就调用 FeishuReporter.on_xxx -> send_msg -> 消息回到飞书

与教材的差别：教材用 Webhook（需要公网地址），这里用「长连接」，
由本机主动连上飞书开放平台，普通电脑就能跑，不需要 HTTP 服务。
"""
import json
import logging
import os
import re
import sys
import threading

import lark_oapi as lark
from lark_oapi.api.im.v1 import (
    CreateMessageRequest,
    CreateMessageRequestBody,
    P2ImMessageReceiveV1,
)

from internal.engine.loop import AgentEngine
from internal.engine.reporter import Reporter

log = logging.getLogger(__name__)


def _parse_post_content(content: str) -> str:
    """解析富文本(post)消息。

    飞书里带格式、带换行或粘贴进来的内容会以 post 形式下发，结构是
        {"zh_cn": {"title": "", "content": [[{"tag": "text", "text": "..."}, ...]]}}
    每个内层列表是一段（一行），把里面的 text 节点拼起来即可。
    """
    try:
        data = json.loads(content)
    except (TypeError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    # 多语言包装：{"zh_cn": {...}} / {"en_us": {...}}
    if "content" not in data:
        for value in data.values():
            if isinstance(value, dict) and "content" in value:
                data = value
                break

    lines: list[str] = []
    for paragraph in data.get("content") or []:
        if not isinstance(paragraph, list):
            continue
        parts: list[str] = []
        for node in paragraph:
            if not isinstance(node, dict):
                continue
            tag = node.get("tag")
            if tag in ("text", "a", "md"):        # 纯文本 / 链接 / Markdown
                parts.append(node.get("text", "") or node.get("href", ""))
            # tag == "at" 时是 @机器人 的占位节点，直接丢掉
        lines.append("".join(parts))
    return "\n".join(lines)


def parse_text_message(message) -> str:
    """从飞书 SDK 的 message 对象里取出纯文本。

    - text 类型：直接取 {"text": "..."}，去掉群聊 @机器人 的 @_user_1 占位符
    - post 类型（富文本、带格式或粘贴的多行内容）：按段落拼出纯文本
    - 图片、文件、表情等其它类型返回 ""
    单独抽成函数：既方便离线测试，也让事件回调只保留流程。
    """
    if message.message_type == "text":
        try:
            content = json.loads(message.content).get("text", "")
        except (TypeError, ValueError, AttributeError):
            return ""
    elif message.message_type == "post":
        content = _parse_post_content(message.content)
    else:
        return ""
    return re.sub(r"@_user_\d+", "", content).strip()


class FeishuBot:
    """飞书机器人"接收端"：负责听消息、把消息交给引擎去跑。"""

    def __init__(self, eng: AgentEngine):
        """初始化：读取飞书凭证，创建一个用于调用飞书 OpenAPI 的客户端。

        eng: 已经装配好 Provider 和工具的 Agent 引擎，所有消息共用这一个引擎。
        """
        # 从环境变量读取应用凭证（在飞书开发者后台「凭证与基础信息」里获取）
        app_id = os.getenv("FEISHU_APP_ID")
        app_secret = os.getenv("FEISHU_APP_SECRET")

        if not app_id or not app_secret:
            sys.exit("请设置 FEISHU_APP_ID 和 FEISHU_APP_SECRET")

        # SDK 会用 app_id/app_secret 自动换取并刷新访问令牌（tenant_access_token）
        client = lark.Client.builder().app_id(app_id).app_secret(app_secret).build()

        self.client = client
        self.app_id = app_id
        self.app_secret = app_secret
        self.engine = eng
        # 同一时刻只允许一个 Agent 运行：所有线程共用这一把锁。
        # 如果写在 handle_agent_run 里，每次调用都新建一把锁，等于没锁。
        self.run_lock = threading.Lock()

    def get_event_dispatcher(self) -> lark.EventDispatcherHandler:
        """创建"事件分发器"：告诉 SDK 收到哪种事件时该调用哪个函数。

        这里只注册了一种事件 —— 收到消息（im.message.receive_v1）。
        """
        # 长连接模式下飞书不做加密/验签，这两个值留空即可
        encrypt_key = os.getenv("FEISHU_ENCRYPT_KEY", "")
        verify_token = os.getenv("FEISHU_VERIFY_TOKEN", "")

        def on_message_receive(event: P2ImMessageReceiveV1) -> None:
            """每当有人给机器人发消息（私聊或群里 @ 它），SDK 就会调用这个函数。"""
            message = event.event.message

            # 图片、文件、表情等拿不到文字的消息类型直接忽略（带上原文，方便排查）
            if message.message_type not in ("text", "post"):
                log.info("[Feishu] 忽略暂不支持的消息类型: %s | %s",
                         message.message_type, (message.content or "")[:120])
                return

            # 取出文字，并去掉群里 @机器人 留下的标记（形如 {"text":"@_user_1 帮我看看"}）
            content_str = parse_text_message(message)
            if not content_str:
                log.info("[Feishu] 消息内容为空，忽略")
                return

            # chat_id 标识"是哪个会话"（某个私聊或某个群），回消息时要用它
            chat_id = message.chat_id
            log.info("[Feishu] 收到会话 %s 消息: %s", chat_id, content_str)

            # 后台线程运行 Agent：回调必须在 3 秒内返回，否则飞书会判定超时并重推消息
            # （重推就会把同一个任务跑两遍）。开线程后本函数立刻返回，不阻塞收消息。
            threading.Thread(
                target=self.handle_agent_run, args=(chat_id, content_str), daemon=True
            ).start()

        # builder 模式：创建分发器 -> 注册"收到消息"的处理函数 -> 构建完成
        handler = (
            lark.EventDispatcherHandler.builder(encrypt_key, verify_token)
            .register_p2_im_message_receive_v1(on_message_receive)
            .build()
        )
        return handler

    def handle_agent_run(self, chat_id: str, prompt: str):
        """在后台线程里真正运行 Agent。

        chat_id: 消息来自哪个会话，Agent 的所有汇报都发回这里
        prompt:  用户发来的文字，作为本次任务交给引擎
        """
        # 每条消息新建一个汇报员，绑定到对应会话，保证不同会话的回复不会串
        reporter = FeishuReporter(client=self.client, chat_id=chat_id)

        # 拿到锁才开始运行，其他消息在此排队，避免多个 run() 同时改 workspace
        with self.run_lock:
            try:
                self.engine.run(prompt, reporter)
            except Exception as e:  # noqa: BLE001 - 引擎异常要发回飞书，不能只留在终端
                log.error("[Feishu] Agent 运行崩溃: %s", e)
                reporter.send_msg(f"❌ Agent 运行崩溃: {e}")


class FeishuReporter(Reporter):
    """把引擎的关键事件转发到飞书会话（实现 engine.Reporter 接口）。

    是飞书机器人的"发送端"：引擎调用 on_xxx，它就把对应文字发到飞书。
    """

    def __init__(self, client: lark.Client, chat_id: str):
        """client:  飞书 API 客户端（从 FeishuBot 传进来共用）
        chat_id: 要把消息发到哪个会话"""
        self.client = client
        self.chat_id = chat_id

    def send_msg(self, text: str):
        """调用飞书「发送消息」API，把一段纯文本发到 self.chat_id 对应的会话。

        下面 4 个 on_xxx 方法最终都调用它。
        """
        # 飞书要求 content 是 JSON 字符串，如 {"text": "你好"}；
        # ensure_ascii=False 让中文保持原样，而不是变成 \u4f60\u597d
        content_str = json.dumps({"text": text}, ensure_ascii=False)

        # receive_id_type("chat_id") —— 告诉飞书下面的 receive_id 是一个会话 ID
        msg_req = (
            CreateMessageRequest.builder()
            .receive_id_type("chat_id")
            .request_body(
                CreateMessageRequestBody.builder()
                .receive_id(self.chat_id)
                .msg_type("text")
                .content(content_str)
                .build()
            )
            .build()
        )

        # 真正发出请求；失败时（如权限没开、chat_id 不对）在终端打印原因
        resp = self.client.im.v1.message.create(msg_req)
        if not resp.success():
            log.error("[Feishu] 发送消息失败: code=%s msg=%s", resp.code, resp.msg)

    def on_thinking(self):
        self.send_msg("🤔 模型正在慢思考 (Thinking)...")

    def on_tool_call(self, tool_name: str, args: str):
        self.send_msg(f"🛠️ 正在执行工具: {tool_name}\n参数: {args}")

    def on_tool_result(self, tool_name: str, result: str, is_error: bool):
        """工具执行完毕 -> 失败时把错误内容发出来；成功时只报"成功"，不刷屏。"""
        if is_error:
            self.send_msg(f"⚠️ 执行报错 ({tool_name}): \n{result}")
        else:
            self.send_msg(f"✅ 执行成功 ({tool_name})")

    def on_message(self, content: str):
        """模型给出了文字回复 -> 原样转发给用户。"""
        self.send_msg(content)
