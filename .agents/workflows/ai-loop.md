---
description: 显式启动 Antigravity + Codex 桌面工作流，使用受限本地 MCP 派发和审查
---

# 双桌面指挥流程

仅在用户显式调用 `/ai-loop` 且已批准当前子任务时执行。保持 Antigravity 在左、Codex 在右，双方打开绑定的同一 Worktree。

1. 使用 `ai-loop/status` 检查绑定、暂停/熔断状态；读取执行区 `.ai-loop/STATE.md`、根 `AGENTS.md` 和必要源码。若未绑定，按当前启用的启动模式处理：
   - **严格隔离模式（默认，Antigravity 禁用 `command(*)`）**：提示人工执行 `worktree.ps1` 与 `bridge.py --call bind`，不自行运行命令或换会话。
   - **受审批代办初始化模式（可选便捷模式）**：仅在初始化/绑定阶段经人工逐条批准运行固定脚本（`worktree.ps1` 与 `bridge.py --call bind`），绑定完成后立即切回纯 MCP 控制流。
2. 将单一独立子任务写为 `.ai-loop/requests/<task-id>.md`。`dispatch` 同时兼容主控目录 `.ai-loop/` 与当前绑定 Worktree 的 `.ai-loop/requests/`（传入相对路径时优先查找主控目录，未找到时再查找绑定 Worktree 的 `.ai-loop/requests/`；推荐直接写到当前绑定 Worktree 的 `.ai-loop/requests/<task-id>.md` 并传入其绝对路径）。编写正文前，若环境中存在 `prompt-teacher` 技能则优先使用它整理任务指令；不存在时按内置结构化模板（开发目标、已核实背景与路径、任务范围与排除项、具体要求与步骤、验收标准与验证方式）写清正文，再附上 JSON 清单（`allow_paths`、`deny_paths`、固定 `test_ids` 和显式 `$技能名`）。不得把任意命令写入接口参数。
3. 使用 `ai-loop/dispatch(task_path, round, session_id)`。记录返回 `run_id`；重试投递必须用相同任务单、`task_id` 和 `round`，不能改名绕过三轮限制。活动轮次（`active != null`）期间不得修改主控目录的 `tools/ai_loop/*.py` 或 `policy.json`。
4. **按任务规模自适应等待**：`dispatch` 后使用 `ai-loop/wait(run_id, seconds=10)` 或 `poll` 确认状态（单次 `wait` 不超过 15 秒）。短任务或冒烟测试可直接短轮询；预计耗时较长的编码任务，确认进入 `WAITING` 后可改用会话内置 `schedule`（每 2～5 分钟唤醒 `poll` 一次）减少空转消耗。超时或审批阻塞时提示人工看右侧桌面，禁止解析终端日志猜测完成。
5. READY 后调用 `verify_and_report(run_id)`；此调用只启动后台验收。在 `VERIFYING` 阶段短轮询 `wait(run_id, seconds=15)`（长测试可间隔等待），直到 PASSED、FAILED 或 HALTED。
6. 读取宿主报告（已内联执行摘要）、真实测试日志、Diff 和摘要。独立审查行为、范围、测试完整性。PASSED 只代表机械检查通过，仍需审查。
7. 通过则调用 `review(run_id, decision="approve", note=审查结论)`。未通过且允许重试时调用 `review(..., decision="retry")`，写下一轮任务单；沿用 `task_id`、递增 `round`，最多 3 轮。
8. 越界、信号不符、空编码改动、连续两轮近似错误、第三轮失败或安全问题，调用 `review(..., decision="halt")` 或保留已有 HALTED；不要自动恢复、删除证据或降低测试要求。
9. 用户要求暂停立即调用 `pause`，取消未完成定时器，并提示用户在 Codex 桌面点击停止；不要杀死不属于本轮的进程。`resume` 只解除普通暂停，不能解除熔断。
10. 更新精简 `.ai-loop/STATE.md`（最多 200 行）并分别记录两端上下文/费用来源；未获取到的数据填 `unknown`，不把两端 token 相加当作一个上下文。
11. 半自动模式每轮先给用户看审查结论，再决定 `approve`/`retry`；全自动仅限用户已授权的单一子任务。切换模式不能扩大文件、命令、轮次和合并权限。
12. 独立子任务验收、人工合并后结束循环；双端新建会话清空上下文，读取 `.ai-loop/STATE.md` + 仓库现状，人工重新绑定 UUID。不得假装旧会话已经清空。

编码循环期间唯一执行入口是本项目 MCP 服务；禁止 Antigravity 随意运行业务或测试 Shell。原生文件读取用于审查，文件写入仅限允许的 `.ai-loop/requests/` 与 `STATE.md`。桥接脚本、策略和权限配置由人工维护。

会话压缩只用于同一复杂子任务中途保连续性；压缩阈值根据实际模型窗口与长上下文计价边界配置，不写死 token 数。
