# 环境检查记录

检查日期：2026-12-01（Asia/Shanghai）。检查没有修改业务代码、全局 Codex 配置或 Antigravity 配置。

| 项目 | 实测结果 |
|---|---|
| 目标目录 | C:\Users\小晓\Desktop\焚决；最初为空、无 Git 仓库 |
| OS | Windows 11 家庭中文版，64 位，10.0.26300 |
| PowerShell | 7.6.9 |
| Python | 3.12.10，C:\Users\小晓\AppData\Local\Programs\Python\Python312\python.exe |
| Git | 2.51.2.windows.1，F:\Git\cmd\git.exe |
| Node | 24.16.0；本工具不依赖 Node |
| Codex CLI | 0.169.1，原生 Windows codex.exe |
| queue | `codex queue --thread <UUID> --message <TEXT>` 可用；支持 --resume |
| Codex 桌面 | 已安装；桌面进程使用本机同一份 codex.exe 作为 app-server |
| 会话数据根 | C:\Users\小晓\.codex；当前桌面会话在 session_index.jsonl 中可见 |
| WSL | 当前链路不经过 WSL；枚举到的发行版是 docker-desktop |
| Antigravity | 2.36.0；用户目录和 Public 目录均有安装，辅助脚本选择用户目录 |
| 业务技术栈 | 未建立；不能据此声称任何业务测试通过 |
| 本仓库测试 | Python unittest，固定 ID bridge-unit |

## 已核实的限制

- queue 成功只表示入队；--resume 恢复失败仍可能返回成功，最终以桌面落盘和宿主报告为准。
- 独立桌面会话由用户提供，桥接不偷偷创建 CLI 会话替代。
- MCP 配置只提供片段，不自动覆盖全局 mcpServers 或权限策略。
- Antigravity 的旧 Workflow 仍可使用，但官方已建议迁移至显式 Agent Skill；本交付保留 Workflow。
- 文件摘要与唯一标识防残留、损坏和误绑定，不等同对同一 OS 用户恶意进程的密码学隔离。
- Worktree 是 Git 修改隔离，不是 OS 沙箱；必须按手册将 Codex 写权限限定于执行区、禁止 Antigravity Shell。

官方参考：

- https://learn.chatgpt.com/docs/developer-commands
- https://learn.chatgpt.com/docs/windows/windows-app
- https://antigravity.google/docs/mcp/
- https://antigravity.google/docs/permissions/
- https://antigravity.google/docs/ide/workflows/
- https://antigravity.google/docs/migration/workflows-to-skills/
