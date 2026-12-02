---
name: ai-loop-controller
description: Use when the user explicitly invokes the Antigravity and Codex desktop coding loop for an approved subtask in this repository.
---

# 双桌面指挥入口

仅在显式调用 `$ai-loop-controller` 或 `/ai-loop-controller` 时使用。先读根 `AGENTS.md` 与 `.ai-loop/STATE.md`，再完整读取 [指挥 Workflow](../../workflows/ai-loop.md)；具体 MCP 注册与桌面绑定见 [操作手册](../../../docs/ai-loop-quickstart.md)。

## 启动与绑定模式（严格区分两类授权边界）

先调用已挂载的 `ai-loop/status` 确认绑定。若尚未绑定或需开启新任务 Worktree，按当前授权模式处理：

- **严格隔离模式（默认，Antigravity 禁用 `command(*)`）**：提示人工按操作手册执行 `tools/ai_loop/worktree.ps1` 和 `bridge.py --call bind`，Antigravity 不请求也不执行命令行。
- **受审批代办初始化模式（可选便捷模式）**：仅在用户明确允许于初始化阶段审批命令时使用：
  1. 经用户审批代跑 `.\tools\ai_loop\worktree.ps1 -Action start -Name <任务名>`（`[a-z0-9][a-z0-9-]*`）创建隔离 Worktree 并贴出路径。
  2. 提示用户在右侧 **Codex 桌面** 将该 Worktree 加为项目 → 新建聊天 → 权限选 **工作区写入（workspace-write）** → 发一句只读消息确认。
  3. 以只读方式检索 `CODEX_HOME` 下匹配的 `state_*.sqlite`（与 `core.py` 一致，不写死具体库编号）核对 `cwd` 与受限权限（禁止修改数据库），写出 `.ai-loop/bind.json` 并经用户审批代跑 `bridge.py --call bind`。
  4. 绑定完成并由 `ai-loop/status` 复核后，立即切回纯 MCP 控制流，编码与测试阶段不再运行业务或测试 Shell。

## 任务单生成与自适应等待

- **任务单编写**：任务单可放在主控目录 `.ai-loop/requests/` 或当前绑定 Worktree 的 `.ai-loop/requests/`（传入相对路径时优先解析主控目录 `.ai-loop/`，未找到再解析绑定 Worktree 的 `.ai-loop/requests/`；建议优先写到当前绑定 Worktree 的 `.ai-loop/requests/<task-id>.md` 并传绝对路径）。编写正文前，若环境中存在 `prompt-teacher` 技能优先使用它生成结构化指令；若不存在，按内置结构化模板（开发目标、已核实背景与路径、任务范围与排除项、具体要求与步骤、验收标准与验证方式）写出自包含正文。
- **等待节奏**：`dispatch` 后使用 `wait`（单次不超过 15 秒）或 `poll` 跟踪。短任务或冒烟测试可直接短轮询；较长编码任务确认进入 `WAITING` 后，可用会话内置 `schedule`（建议每 2～5 分钟唤醒 `poll` 一次）减少轮询开销。活动轮次（`active != null`）期间禁止修改主控目录的 `tools/ai_loop/*.py` 或 `policy.json`。

## 固定 MCP 控制约束

按 Workflow 执行。仅调用已暴露的八个固定工具：`dispatch`、`poll`、`wait`、`verify_and_report`、`review`、`pause`、`resume`、`status`；不要臆造 `pause_run`、`create_session`、`read_report` 等接口。文件审查使用已有只读能力，不把任意 Shell 命令交给桥接。

工具缺失、UUID 错误、目录/权限不匹配时说明具体问题，保持停止；不要改用 `codex exec` 或其他 CLI agent。

`dispatch` 和 `verify_and_report` 都是启动操作；收到返回值后按任务规模跟进等待，不能把启动成功当成完成。`wait` 每次不超过 15 秒。

旧 `run_id` 的 `.done`、连续两轮近似错误、空编码改动或第三轮失败都转人工；“自动到通过”不授权突破熔断，不可换 `task_id` 重置计数。完成信号必须由当前桌面执行端写出，审查端不能代写。

通过机械检查后审查可信报告和 Diff，再调用 `review`。仅已独立验收且人工合并后双端开新会话；中途压缩不等于换血。两端费用/上下文分别记录，未知值保持 `unknown`。
