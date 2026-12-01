# 双桌面 AI 工作流 Implementation Plan

> **For agentic workers:** 使用 executing-plans 在当前会话实施；用户已确认设计并要求直接执行，不再次索要计划批准。

**Goal:** 交付可审计、可暂停、Windows 中文路径可靠的双桌面工作流。
**Architecture:** 可信主目录 MCP + 持久化短接口 + 独立后台 worker + Git Worktree 执行区。
**Tech Stack:** Python 3.12 标准库、PowerShell 7、Git、Codex queue。
**Spec:** [已确认设计](ai-loop-design.md)

## Global Constraints

- 不修改业务代码；不推送、合并、删除现有资源。
- Git 统一 core.quotepath=false；所有自身文本为 UTF-8；禁止 shell=True。
- wait <= 15 秒；编码最多 3 轮；STATE <= 200 行。
- 先写失败测试，再实现；仅外部 Codex 消息传输使用测试替身。

## Review Focus

1. 中文、空格、换行文件名与大小写、符号链接路径逃逸。
2. 旧信号、信号内容不匹配、并发重复调用及 worker 崩溃。
3. 暂存/未跟踪文件、既有测试、HEAD、测试前后控制文件变更。
4. MCP 断线、日志洪泛、子进程超时和长测试不阻塞短接口。
5. 三轮熔断、近似错误、编码空转与 smoke 零改动的区别。

## Task 1 — 边界与运行协议

- [ ] 在 tools/ai_loop/tests/test_bridge.py 编写真实临时 Git 仓库测试：中文越界、暂存/未跟踪、既有测试保护、路径逃逸、信号绑定、重复请求。
- [ ] 运行 unittest 并确认缺少实现导致断言失败。
- [ ] 实现 core.py 的 Git、路径、状态、协议和 checkpoint 接口。
- [ ] 运行定向测试至通过。

## Task 2 — 异步 worker 与 MCP

- [ ] 编写长任务及时返回、重连、测试退出码/超时、熔断及 JSON-RPC 测试并观察失败。
- [ ] 实现 worker.py、bridge.py；固定测试 ID 映射，stdout 只输出协议。
- [ ] 运行完整 bridge-unit。

## Task 3 — 操作与交接

- [ ] 交付 policy.json、worktree.ps1、AGENTS.md、Workflow、模板和一页手册。
- [ ] 手册提供已核验绝对路径的 MCP JSON，不改用户全局配置。
- [ ] 初始化 Git、审查全部 diff/敏感数据、运行完整验证、首次基线提交。

## Task 4 — 实机验证

- [ ] 创建 .ai-loop/worktrees/desktop-smoke，绑定专用桌面会话。
- [ ] 真正 queue 投递，等待执行端落盘，宿主跑 bridge-unit、产出报告和 checkpoint。
- [ ] 核验无业务 diff、双端会话交接与保留证据。若桌面需要用户操作，明确提示具体动作，不伪造成功。
