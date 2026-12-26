---
description: 显式启动 DualLoop（双驱闭环）Antigravity + Codex 双桌面协作控制循环，使用 12 个受限本地 MCP 工具完成零敲命令对接、派发、巡检、验收与确认后合入
---

# DualLoop（双驱闭环）指挥流程

仅在用户显式触发且已批准当前子任务时执行；保持 Antigravity 在左、Codex 桌面在右，双方打开同一个固定 `work` Worktree。硬性安全与协议边界统一遵循 [项目规则](../../AGENTS.md)，人工排障与 CLI 备选详见 [操作手册](../../docs/ai-loop-quickstart.md)。

1. **检查状态与自检 MCP**：先调用 `status`，查看中文 `summary_zh` / `next_action_zh` 与 `stale_code`；若 `stale_code=true`，先提醒用户在 Antigravity 刷新 MCP 再继续。若尚无工位，调用 `ensure_worktree(name="work")` 幂等创建/复用并告知目录路径。若未绑定，等待用户把 Codex 会话链接（`codex://threads/<UUID>` 或 UUID）贴回聊天框，直接调用 `bind_session(session_id=<原链接>, name="work")` 完成受控绑定（强制校验 `workspace-write` 权限）。
2. **编写并校验任务单**：参照 [任务单模板](../../tools/ai_loop/templates/task.md) 将单一独立子任务写为绑定 Worktree 的 `.ai-loop/requests/<task-id>.md` 并传绝对路径。正文优先使用 `prompt-teacher` 技能生成；若不存在，则按“开发目标、已核实背景与路径、任务范围与排除项、具体要求与步骤、验收标准与验证方式”内置结构化模板写清，并附上严格 JSON 清单（`task_id`、`mode`、`allow_paths`、`deny_paths`、`test_ids`、`skills`）。
3. **派发轮次**：调用 `dispatch(task_path, round, session_id)` 并记录 `run_id`。同轮重试保持幂等、不可篡改任务单或改 `task_id` 绕过轮次限制；活动轮次（`active != null`）期间严禁修改主控目录的 `tools/ai_loop/*.py` 或 `policy.json`。
4. **首帧 5 秒检测 + 5 分钟定时巡检**：
   - `dispatch` 后立刻调用 `wait(run_id, seconds=5)` 检查首帧状态；若返回 `waiting_hint`（例如 `could not resume thread` 未自动唤醒），**当场提醒用户点一下右侧 Codex 线程或审批弹窗**，避免干等。
   - 正常进入 `WAITING` 后，短冒烟可直接 `wait(run_id, seconds=15)` / `poll`；常规及长编码任务改用会话内置 `schedule` 按每 **5 分钟** 定时唤醒 `poll` 一次。仍在 `WAITING` 时不消耗“最多 3 轮”重试次数；禁止解析终端日志猜测完成。
   - `READY` 与终态（`PASSED`/`FAILED`/`HALTED`）时，宿主会按 `policy.json` 自动触发 Windows 原生提示音与气泡通知（若启用）。
5. **启动后台验收**：收到 `READY` 后调用 `verify_and_report(run_id)`，在 `VERIFYING` 阶段用 `wait(run_id, seconds=15)` / `poll` 轮询等待，直至返回 `PASSED`、`FAILED` 或 `HALTED`。
6. **独立审查**：阅读宿主报告（`round-N-report.md` 已内联摘要正文）、测试日志与 Diff，独立核验行为正确性、白名单范围与测试完整性；`PASSED` 仅表示机械检查通过，不代表可直接合入。
7. **下达审查决策（3 轮内自动修复闭环）**：
   - 符合要求：调用 `review(run_id, decision="approve", note="审查结论")`，向用户汇报中文改动要点、测试结果与 Diff 摘要，**等待用户明确说“确认合并”**。
   - **3 轮内自动修复**：测试失败且未触发熔断（`phase == "FAILED"`、`round < 3`、非重复近似报错、无越界）时，由 Antigravity 自动分析日志、调用 `review(run_id, decision="retry", note="定位与修复要点")` 并沿用同一 `task_id`、递增 `round` 派发下一轮，中途不打扰用户。
   - **熔断停机条件**：第 3 轮仍失败、连续两轮近似错误、`code` 模式空改动、越界篡改、信号不符或超时，必须保持 `HALTED`（或调用 `review(..., decision="halt")`）并立即通知用户人工检查；严禁自动调用 `recover`、删证据或弱化测试。
8. **确认后合入、保留绑定与按需换血**：
   - 用户明确回复“确认合并”后，调用 `integrate_approved(run_id, confirm=true, reset_worktree=true, preserve_binding=true)` 将已 `APPROVED` 的 checkpoint 本地 `cherry-pick` 合入干净 `main` 并重置 `work` 工位（**绝不自动 `git push`**）；默认保留当前 Codex 绑定，小任务可连续接下一单。
   - 当用户人工观察到“长上下文”并说“暂停换血”时，取消未触发定时器并调用 `handoff_session(reason="长上下文暂停换血")`，按 [交接模板](../../tools/ai_loop/templates/handoff.md) 将进度、半成品文件与剩余待办精简写入 `.ai-loop/STATE.md`；收到新链接后调用 `bind_session(session_id=<新链接>, name="work", handoff=true, resume=true)` 一步续接并派发接棒任务单。
