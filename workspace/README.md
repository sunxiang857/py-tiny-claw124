# py-tiny-claw

一个小而完整的命令行编程智能体（Agent Harness），从零手写，逐章演进。

## 它能做什么

- 在终端里用自然语言下达任务，模型自己决定调用哪个工具；
- 内置四个基础工具：`read_file` / `write_file` / `edit_file` / `bash`；
- 所有文件操作都被锁定在 `workspace/` 目录内，不会误改项目外的文件；
- 支持两种汇报方式：终端（`TerminalReporter`）与飞书机器人（`FeishuReporter`）。

## 目录结构

```text
py-tiny-claw/
├── cmd/claw/main.py            # 入口：装配引擎，按 RUN_MODE 选择飞书 / 终端
├── internal/
│   ├── engine/loop.py          # 核心循环：慢思考 → ReAct → 汇报
│   ├── engine/reporter.py      # 汇报员接口（4 个方法）
│   ├── engine/terminal_reporter.py
│   ├── feishu/bot.py           # 飞书机器人：收消息 / 发消息
│   ├── provider/openai.py      # DeepSeek（OpenAI 兼容协议）适配器
│   ├── tools/                  # 四个基础工具 + 注册中心
│   └── schema/message.py       # Message / ToolCall 等数据结构
└── workspace/                  # 智能体唯一可写的目录
```

## 快速开始

```bash
pip install -r requirements.txt
export DEEPSEEK_API_KEY="你的 Key"
python cmd/claw/main.py
```

想连飞书，再补两个环境变量 `FEISHU_APP_ID`、`FEISHU_APP_SECRET`，
并把 `main.py` 里的 `RUN_MODE` 设为 `"feishu"`。

## 设计要点

1. **工具与引擎解耦**：引擎只认 Registry 暴露的 `get_available_tools / is_read_only / execute`。
2. **只读并发、涉写串行**：同一轮里多个 `read_file` 并发执行，写操作严格按模型给出的顺序执行。
3. **干活与汇报解耦**：引擎在关键时刻通知 `Reporter`，发到哪里由 `Reporter` 决定 —— 换汇报员就换用法，引擎一行不改。
