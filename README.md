# DualLoop（双驱闭环）— Antigravity + Codex 双桌面协作控制底座

基于本地受限 stdio MCP（12 个固定受控工具）、后台异步 Worker 与 Git Worktree 隔离的“指挥/审查端（Antigravity）+ 执行端（Codex 桌面）”协作底座，原生运行于 Windows + Python 3.12 标准库（零三方依赖，不经过 WSL）。

## 目录地图（人机分层与单一事实来源）

| 路径 | 面向 | 唯一职责 |
|---|---|---|
| [AGENTS.md](AGENTS.md) | 双端 AI | 唯一硬规则源：修改边界、测试保护、`.done` 协议、按需换血与 3 轮熔断铁律 |
| [.agents/workflows/ai-loop.md](.agents/workflows/ai-loop.md) | Antigravity | 唯一指挥流程源：零敲命令对接、首帧 5 秒检测、5 分钟巡检、自动修复与确认后合入 |
| [.agents/skills/ai-loop-controller/SKILL.md](.agents/skills/ai-loop-controller/SKILL.md) | Antigravity | `/ai-loop-controller` 薄触发入口 |
| [docs/ai-loop-quickstart.md](docs/ai-loop-quickstart.md) | 人 | 操作与排障手册：12 工具 MCP JSON、零敲命令主路径、CLI 备选、恢复与同步 |
| [tools/ai_loop/policy.json](tools/ai_loop/policy.json) | 人 / 宿主 | 可信测试白名单、超时配置（`task_timeout_seconds: 3600`）与 Windows 原生通知开关 |
| [tools/ai_loop/templates/](tools/ai_loop/templates/) | 双端 | `STATE.md`（150～200 行）、`task.md` 与 `handoff.md` 长上下文交接模板 |
| [tools/ai_loop/](tools/ai_loop/) | 宿主底座 | `bridge.py` / `core.py` / `worker.py` / `sync.py`、Worktree 脚本与 `tests/` 单测 |

## 迁移到真实业务项目的 4 步 Checklist

1. **一键初始化底座与忽略规则**：运行 `python -X utf8 -B tools/ai_loop/sync.py --target-repo <新项目路径> --init --apply`，自动同步底座文件、模板（含 `handoff.md`）、补齐缺失的 `AGENTS.md` / `policy.json` / `.gitignore`（绝不覆盖已有项目文件）并打印 12 工具 MCP 配置片段。
2. **补齐测试白名单**：在目标仓库的 `tools/ai_loop/policy.json` 中，按固定 `argv` 格式登记真实业务测试命令 ID（底座自带 `bridge-unit`；不要把动态命令参数暴露给 MCP）。
3. **注册 Antigravity 全局 MCP 与权限**：把 `--init` 打印的配置段合并进全局 `mcp_config.json`，刷新后确认暴露 12 个受控工具，按 [操作手册](docs/ai-loop-quickstart.md) 禁用 `command(*)`、仅放行对应 `mcp(...)`。
4. **零命令开工验收**：在 Antigravity 说“准备开工”，AI 自动调 `ensure_worktree` 建好固定工位 `work`；你在 Codex 桌面加一次项目、开空白聊天（`workspace-write` + 一句只读消息）并贴入 `codex://threads/<UUID>`，AI 自动调 `bind_session` 完成绑定并跑通首轮冒烟。

## 设计边界提醒

- 桥接采用本地受限 MCP 与文件 SHA-256 / 唯一标识校验，用于防止状态错乱、旧信号残留与意外越界；`recover`（解熔断）与 `worktree-clean` 仅限人工 CLI，且**绝不自动 `git push`**。它不是 OS 级强沙箱，仍须配合手册中的双端工作区写入权限隔离。
