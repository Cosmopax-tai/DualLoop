---
name: ai-loop-controller
description: Use when the user explicitly invokes the Antigravity and Codex desktop coding loop for an approved subtask in this repository.
---

# 双桌面指挥入口

仅在用户显式调用 `$ai-loop-controller` 或 `/ai-loop-controller`（或将本技能/仓库控制文档拖入会话）时启用。触发后先读取 [项目规则](../../../AGENTS.md) 与 `.ai-loop/STATE.md`，完整指挥步骤严格遵循 [指挥 Workflow](../../workflows/ai-loop.md)，实操命令与排障见 [操作手册](../../../docs/ai-loop-quickstart.md)。

## 固定工位与绑定流程（先调用 `status` 检查）

- **首次建工位（仅一次）**：提示用户按手册执行 `.\tools\ai_loop\worktree.ps1 -Action start -Name work`（或受审批运行），在右侧 Codex 桌面**固定加为项目一次**，以后不删不重加。
- **平时开新聊并绑定**：Codex 在该固定项目下新建空白聊天、设为 `workspace-write` 并发送一条只读消息后，用户提供 `codex://threads/<UUID>`，运行 `.\tools\ai_loop\worktree.ps1 -Action bind -Name work -SessionId <UUID>`（半途换血用 `-Action rebind`）完成绑定；Antigravity `status` 复核后切换回纯 MCP 控制流。

## 关键控制指针

- 仅调用已挂载的 8 个固定 MCP 工具：`dispatch`、`poll`、`wait`、`verify_and_report`、`review`、`pause`、`resume`、`status`；禁止臆造其他接口或改用 `codex exec`。
- 任务单优先写入当前绑定 Worktree 的 `.ai-loop/requests/<task-id>.md` 并传绝对路径；正文优先使用环境中存在的 `prompt-teacher` 技能生成，不存在时按内置结构化模板写清目标、背景、范围、要求与验收标准。
- `dispatch` 后按任务规模自适应等待：短任务或冒烟可用 `wait`（≤ 15 秒）/ `poll`；长编码任务进入 `WAITING` 后，使用内置 `schedule` 定时唤醒调用 `poll`（常规 3～5 分钟，长任务可按用户要求设 15 分钟，配合 `policy.json` 60 分钟超时），轮询未完成不计入 3 轮重试次数。
- **人工长上下文换血协议**：当用户提示后台出现长上下文需要暂停换血时，立即 `pause`、在 `.ai-loop/STATE.md` 记清已完成内容、半成品文件与剩余待办；如存在未结束轮次由用户运行 `worktree.ps1 -Action handoff -Name work` 安全归档并保留未合并代码，拿到新会话 UUID 后执行 `-Action rebind` 与 `resume`，再用 `prompt-teacher` 生成接棒任务单继续推进。
