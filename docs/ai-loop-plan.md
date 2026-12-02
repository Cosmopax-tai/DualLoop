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

- [x] 在 tools/ai_loop/tests/test_bridge.py 编写真实临时 Git 仓库测试：中文越界、暂存/未跟踪、既有测试保护、路径逃逸、信号绑定、重复请求。
- [x] 运行 unittest 并确认缺少实现导致断言失败。
- [x] 实现 core.py 的 Git、路径、状态、协议和 checkpoint 接口。
- [x] 基线版运行定向测试至通过；用户暂停测试后新增的兼容性改动尚未回归。

## Task 2 — 异步 worker 与 MCP

- [x] 编写长任务及时返回、重连、测试退出码/超时、熔断及 JSON-RPC 测试并观察失败。
- [x] 实现 worker.py、bridge.py；固定测试 ID 映射，stdout 只输出协议。
- [x] 基线版完整 bridge-unit 39 项通过，日志保存于 .ai-loop/bridge-unit.log。

## Task 3 — 操作与交接

- [x] 交付 policy.json、worktree.ps1、AGENTS.md、Workflow、显式 Skill、模板和一页手册。
- [x] 手册提供已核验绝对路径的 MCP JSON，不改用户全局配置。
- [x] 初始化 Git、审查全部 diff/敏感数据、运行基线验证、首次基线提交 51c7ad2。

## Task 4 — 实机验证与生产化加固

- [x] 创建 `.ai-loop/worktrees/desktop-smoke`，分支 `ai-loop/desktop-smoke`，并完成专用桌面会话目录与 `workspace-write` / `managed` 权限核验。
- [x] 通过 `dispatch` 真实 `codex queue` 投递并由右侧 Codex 桌面完成落盘与 `.done` 回传，宿主执行 `verify_and_report` 产出报告与安全 `checkpoint`（`39888660-c580-41d5-82d3-a931516bb6f4`）。
- [x] 核验零业务 diff 与双端会话交接后调用 `review(decision="approve")` 通过无害冒烟验收。
- [x] 完成生产化加固（`ignored_files()` 窄化至 `.ai-loop/`、`poll()` 超时逻辑清理、`bridge.py` JSON-RPC 空值/编码防护、`requests/` 双向解析、自适应轮询与规则对齐、`policy.json` 超时 `1800` 秒、测试临时目录清理），并跑通完整 `bridge-unit` 回归与主分支封板提交。

## 当前交付状态

已完成双桌面无害冒烟验收（`desktop-smoke` `APPROVED`）及后续生产化加固改造，`bridge-unit` 全套 51 项单元测试全部通过，已清理过渡用 `desktop-smoke` Worktree 并在 `main` 分支完成封板。
