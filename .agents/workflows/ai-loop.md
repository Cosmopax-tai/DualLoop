---
description: 显式启动 Antigravity + Codex 双桌面协作控制循环，使用受限本地 MCP 派发、轮询、验收与审查
---

# 双桌面指挥流程

仅在用户显式触发且已批准当前子任务时执行；保持 Antigravity 在左、Codex 桌面在右，双方打开同一个绑定的 Worktree。硬性安全与协议边界统一遵循 [项目规则](../../AGENTS.md)，环境安装、绑定命令与故障处理详见 [操作手册](../../docs/ai-loop-quickstart.md)。

1. **核对状态与绑定**：调用 `status` 检查绑定、暂停与熔断状态；读取执行区 `.ai-loop/STATE.md`、根 [AGENTS.md](../../AGENTS.md) 与必要源码。若尚未绑定，提示用户基于固定 Worktree 槽位完成 Codex 新会话绑定（`-Action bind` 或半途换血 `-Action rebind`）后再继续。
2. **编写并校验任务单**：参照 [任务单模板](../../tools/ai_loop/templates/task.md) 将单一独立子任务写为 `.ai-loop/requests/<task-id>.md`（`dispatch` 优先解析主控 `.ai-loop/`，未找到时解析绑定 Worktree 的 `.ai-loop/requests/`；推荐写到绑定 Worktree 并传绝对路径）。正文编写优先使用环境中可用的 `prompt-teacher` 技能；若不存在，则按“开发目标、已核实背景与路径、任务范围与排除项、具体要求与步骤、验收标准与验证方式”内置结构化模板写清，并附上严格 JSON 清单（`task_id`、`mode`、`allow_paths`、`deny_paths`、`test_ids`、`skills`）。
3. **派发轮次**：调用 `dispatch(task_path, round, session_id)` 并记录 `run_id`。同轮重试保持幂等、不可篡改任务单或改 `task_id` 绕过轮次限制；活动轮次（`active != null`）期间严禁修改主控目录的 `tools/ai_loop/*.py` 或 `policy.json`。
4. **自适应轮询等待**：`dispatch` 后使用 `wait(run_id, seconds=10)`（单次不超过 15 秒）或 `poll` 跟踪，关注返回的 `delivery_note`、`waiting_hint` 与 `remaining_seconds` 诊断信息。短任务或冒烟可直接短轮询；较长编码任务进入 `WAITING` 后改用会话内置 `schedule`（常规每 3～5 分钟、长任务可设为 15 分钟，与 `policy.json` 3600 秒超时配合）唤醒 `poll` 一次。只要仍在 `WAITING` 就不消耗“最多 3 轮”重试次数；禁止解析终端日志猜测完成。
5. **启动后台验收**：收到 `READY` 后调用 `verify_and_report(run_id)`，在 `VERIFYING` 阶段用 `wait(run_id, seconds=15)` / `poll` 轮询等待，直至返回 `PASSED`、`FAILED` 或 `HALTED`。
6. **独立审查**：阅读宿主报告（`round-N-report.md` 已内联摘要正文）、测试日志与 Diff，独立核验行为正确性、白名单范围与测试完整性；`PASSED` 仅表示机械检查通过，不代表可直接放行。
7. **下达审查决策（3 轮状态机）**：
   - 符合要求：调用 `review(run_id, decision="approve", note="审查结论")`。
   - 允许重试（未超 3 轮）：在半自动模式下先向用户汇报并确认，再调用 `review(..., decision="retry")`，沿用同一 `task_id`、递增 `round` 编写下一轮任务单。
   - **熔断停机条件**：第 3 轮仍失败、连续两轮近似错误、`code` 模式空改动、越界篡改、信号不符或超时，必须调用 `review(..., decision="halt")` 或保持 `HALTED` 并转人工，严禁自动恢复、删证据或弱化测试。
8. **长上下文暂停换血与收尾同步**：
   - 用户人工判断出现长上下文需要换血或暂停时，立即调用 `pause`、取消未触发定时器并更新 `.ai-loop/STATE.md` 记清当前进度与半成品文件；若存在活动轮次且需保留半成品换新会话，由用户执行 `worktree.ps1 -Action handoff` 后在新聊天中 `-Action rebind` 并 `resume`，再由 Antigravity 用 `prompt-teacher` 生成接棒任务单继续。
   - 审查 `APPROVED` 且人工合回主项目 `main` 后，执行 `worktree.ps1 -Action reset` 将固定槽位同步到最新 `main`、更新 `.ai-loop/STATE.md` 并为下一个任务切换新会话。
