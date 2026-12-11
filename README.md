# 双桌面 AI 协作控制底座（Antigravity + Codex）

基于本地受限 stdio MCP、后台异步 Worker 与 Git Worktree 隔离的“指挥/审查端（Antigravity）+ 执行端（Codex 桌面）”协作模板底座，原生运行于 Windows + Python 3.12 标准库（零三方依赖，不经过 WSL）。

## 目录地图（人机分层与单一事实来源）

| 路径 | 面向 | 唯一职责 |
|---|---|---|
| [AGENTS.md](AGENTS.md) | 双端 AI | 唯一硬规则源：修改边界、测试保护、`.done` 协议、上下文与换血铁律 |
| [.agents/workflows/ai-loop.md](.agents/workflows/ai-loop.md) | Antigravity | 唯一指挥流程源：编排步骤、自适应等待、审查与 3 轮熔断状态机 |
| [.agents/skills/ai-loop-controller/SKILL.md](.agents/skills/ai-loop-controller/SKILL.md) | Antigravity | `/ai-loop-controller` 薄触发入口与两种启动模式路由 |
| [docs/ai-loop-quickstart.md](docs/ai-loop-quickstart.md) | 人 | 操作与排障手册：Worktree 启停、会话绑定、MCP JSON、权限与恢复 |
| [tools/ai_loop/policy.json](tools/ai_loop/policy.json) | 人 / 宿主 | 可信测试白名单与超时配置（`task_timeout_seconds: 3600`） |
| [tools/ai_loop/templates/](tools/ai_loop/templates/) | 双端 | `STATE.md`（150～200 行）与 `task.md` 任务单标准模板 |
| [tools/ai_loop/](tools/ai_loop/) | 宿主底座 | `bridge.py` / `core.py` / `worker.py` / `sync.py`、Worktree 脚本与 `tests/` 单测 |

## 迁移到真实业务项目的 4 步 Checklist

1. **复制/同步底座文件并配置忽略规则**：使用 `tools/ai_loop/sync.py`（或手工复制 `tools/ai_loop/`、`.agents/`、`AGENTS.md`）同步到目标业务仓库，并确认目标仓库的 `.gitignore` 包含 `.ai-loop/`（以及 `__pycache__/`、`*.py[cod]`）。
2. **补齐测试白名单**：在目标仓库的 `tools/ai_loop/policy.json` 中，按固定 `argv` 格式登记真实业务测试命令 ID（底座自带 `bridge-unit`；不要把动态命令参数暴露给 MCP）。
3. **注册 Antigravity 全局 MCP 与权限**：在 Antigravity 全局 `mcp_config.json` 中新增或更新该目标仓库的 `--repo` 路径与 `cwd`，并按 [操作手册](docs/ai-loop-quickstart.md) 配置禁用 `command(*)`、仅放行对应 `mcp(...)` 工具。
4. **初始化状态并执行首轮冒烟**：基于 [STATE 模板](tools/ai_loop/templates/STATE.md) 初始化目标仓库 `.ai-loop/STATE.md`，使用 `worktree.ps1 -Action start -Name work` 创建固定 Worktree 槽位并 `-Action bind` 绑定专用 Codex 桌面会话（`workspace-write`），先跑通 `make-smoke` 验收后再派发业务任务。

## 设计边界提醒

- 桥接采用本地受限 MCP 与文件 SHA-256 / 唯一标识校验，用于防止状态错乱、旧信号残留与意外越界；它不是 OS 级强沙箱，仍须严格配合手册中的双端工作区写入权限隔离。
