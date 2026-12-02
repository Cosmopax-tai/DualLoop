# 当前交付状态

更新时间：2026-12-02，Asia/Shanghai。

## 已交付

- 原生 Windows Python 标准库桥接，无额外 Python 依赖（`find_native_codex()` 自动定位原生 `codex.exe`）。
- 本地 stdio MCP：`dispatch`、`poll`、`wait`（单次不超过 15 秒）、`verify_and_report`、`review`、`pause`、`resume`、`status`；已加固 JSON-RPC `null` 参数与异常编码输入防护。
- 投递与验收由后台 worker 执行；幂等、`WAITING` 超时停机、异常 worker 停机与迟到回调防护。
- 唯一 `run_id` + `round` + `session_id` + Worktree + 任务/结果哈希的 `.done` 协议；`dispatch` 同时兼容主控 `.ai-loop/` 与绑定 Worktree `.ai-loop/requests/`。
- Git 统一 `quotepath=false`、NUL 路径、UTF-8；已跟踪、暂存、未跟踪及 `.ai-loop/` 忽略区域边界校验（不误扫业务仓库常规构建/依赖忽略目录）。
- 宿主白名单测试（`task_timeout_seconds: 1800`）、既有测试保护、每轮五份产物（`round-N-report.md` 内联摘要正文）和安全 checkpoint。
- 三轮上限、重复错误与空改动熔断；普通暂停、人工恢复和双端 `STATE.md`（150～200 行，上限 200 行）交接机制。
- Worktree 启停/状态/布局辅助脚本（兼容 Windows PowerShell 5.1 与 PowerShell 7）、`AGENTS.md`、Workflow、显式 Skill（`.agents/skills/ai-loop-controller/`）和完整操作手册。

## 已有验证证据

- **完整单元测试（`bridge-unit`）**：51 项全部通过，无跳过或放宽断言，运行后 `.ai-loop/selftests/` 自动清理无残留。命令：

```powershell
python -I -X utf8 -B -m unittest discover -s tools/ai_loop/tests -p 'test_*.py' -v
```

- **真实双桌面无害冒烟（`desktop-smoke`）**：已通过 `Antigravity -> MCP -> Codex 桌面 -> 宿主 bridge -> Antigravity 审查` 闭环验收（`run_id: 39888660-c580-41d5-82d3-a931516bb6f4`），`diff.patch` 为空、checkpoint `bea611310c0f7e714f37853fb69638aec4d2644c` 已生成并获 `review(approve)`。

## 封板与接入说明

- Antigravity 全局 MCP/权限需按 `docs/ai-loop-quickstart.md` 手工合入对应配置，不自动覆盖用户全局文件。
- 不自动推送远程（`git push`）；本仓库为工作流母版仓，接入真实业务项目时再在对应项目的 `tools/ai_loop/policy.json` 中配置白名单测试命令。
- 过渡验收用的 `.ai-loop/worktrees/desktop-smoke` 已在验收与封板收尾阶段清理。
