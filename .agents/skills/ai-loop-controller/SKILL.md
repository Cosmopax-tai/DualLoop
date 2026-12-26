---
name: ai-loop-controller
description: Use when the user explicitly invokes the Antigravity and Codex desktop coding loop for an approved subtask in this repository.
---

# DualLoop（双驱闭环）指挥入口

仅在用户显式调用 `$ai-loop-controller` 或 `/ai-loop-controller`（或将本技能/仓库控制文档拖入会话）时启用。触发后先读取 [项目规则](../../../AGENTS.md) 与 `.ai-loop/STATE.md`，完整指挥步骤严格遵循 [指挥 Workflow](../../workflows/ai-loop.md)，人工排障与可选 CLI 见 [操作手册](../../../docs/ai-loop-quickstart.md)。

## 零敲命令闭环（默认主路径）

- **开工建工位**：用户说“准备开工”时先调 `status`（若 `stale_code=true` 先提示刷新 MCP），再调 `ensure_worktree(name="work")` 幂等创建/复用固定工位，告诉用户工位绝对路径。
- **贴链接即绑定**：用户在 Codex 桌面该固定项目下新建空白聊天（`workspace-write` + 一句只读消息）并贴入 `codex://threads/<UUID>` 后，直接调 `bind_session(session_id=<原链接>, name="work")` 完成绑定（自动提取 UUID 并强制核验权限）。
- **半途长上下文换血**：用户说“暂停换血”时调 `handoff_session(reason=...)`，按 [交接模板](../../../tools/ai_loop/templates/handoff.md) 更新 `.ai-loop/STATE.md`；收到新链接后调 `bind_session(session_id=<新链接>, name="work", handoff=true, resume=true)` 一步续接。
- **合并后默认保留绑定**：任务 `APPROVED` 后向用户汇报改动要点与 Diff 摘要；用户明确回复“确认合并”后调 `integrate_approved(run_id, confirm=true)` 合入干净 `main` 并重置 `work`（绝不自动 `git push`），默认保留当前 Codex 绑定供连续做下一个小任务。

## 关键控制边界

- 仅调用已挂载的 **12 个固定受控 MCP 工具**：`dispatch`、`poll`、`wait`、`verify_and_report`、`review`、`pause`、`resume`、`status`、`ensure_worktree`、`bind_session`、`handoff_session`、`integrate_approved`；禁止臆造其他接口、调用 `codex exec` 或绕过人工执行 `recover` / `worktree-clean`。
- 任务单优先写入当前绑定 Worktree 的 `.ai-loop/requests/<task-id>.md` 并传绝对路径；正文优先使用 `prompt-teacher` 生成，否则使用内置结构化模板。
- `dispatch` 后先短等 **5 秒**（`wait(run_id, seconds=5)`）排查 `waiting_hint` 防止未唤醒干等；正常进入 `WAITING` 后用 `schedule` 按每 **5 分钟** 定时唤醒 `poll`；3 轮内非熔断失败自动 `review(retry)` 并派发修复轮。
