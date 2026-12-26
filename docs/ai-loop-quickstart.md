# DualLoop（双驱闭环）：操作与排障手册

本手册面向人工操作与排障；AI 端硬规则见 [AGENTS.md](../AGENTS.md)，指挥编排流程见 [指挥 Workflow](../.agents/workflows/ai-loop.md)。

## 日常使用（零敲命令主路径）

完成一次 MCP 配置后，日常无需手工敲命令：

1. **说“准备开工”**：Antigravity 调 `ensure_worktree(name="work")` 幂等创建/复用固定工位，并告知工位绝对路径（如 `C:\Users\小晓\Desktop\双驱闭环\.ai-loop\worktrees\work`）。
2. **贴 Codex 链接**：你在右侧 Codex 桌面固定项目下新建空白聊天（权限设为 **`workspace-write`**，发一句只读消息保存权限），直接把整条 `codex://threads/<UUID>` 链接贴进 Antigravity 聊天框，AI 调 `bind_session` 自动提取 UUID 并完成权限校验绑定。
3. **自动巡检与 3 轮自愈**：派活后 AI 先短等 **5 秒** 查首帧状态（防未唤醒干等），随后每 **5 分钟** 定时巡检；3 轮内测试失败自动打回重试，仅在**验收通过待合并**、**触发熔断**或**你喊换血**时找你（并伴随 Windows 原生提示音与气泡通知）。
4. **点头合并与连续干活**：审查 `APPROVED` 后 AI 给你改动要点与 Diff 摘要；你回复**“确认合并”**后 AI 调 `integrate_approved` 本地 `cherry-pick` 合进干净 `main` 并重置 `work` 工位（**绝不自动 `git push`**），默认保留当前 Codex 绑定供连续做下一个小任务。
5. **半途长上下文换血**：看到后台提示长上下文时直接说“暂停换血”，AI 调 `handoff_session` 归档半成品并按 [交接模板](../tools/ai_loop/templates/handoff.md) 更新 `.ai-loop/STATE.md`；你在 Codex 原 `work` 项目新建空白聊天并把新链接贴回来，AI 调 `bind_session(handoff=true, resume=true)` 一步续接。

## 前置环境

- 原生 Windows、Python 3.12（仅标准库）、Git、原生 Windows `codex.exe`（支持 `codex queue --thread <UUID> --message <TEXT> --resume`），以及 Antigravity 与 Codex 桌面客户端；链路不经过 WSL，不要把 WSL 的 `HOME` 与 Windows `CODEX_HOME` 混用。
- 仍推荐禁用 `command(*)`、仅授权对应 `mcp(ai-loop/*)`，让所有受控动作走 12 个固定 MCP 工具；解熔断（`recover`）与彻底删工位（`clean`）仅限人工在终端执行。

## 1. 注册 Antigravity MCP（12 个固定受控工具）

在 Antigravity 的 `mcp_config.json` 中合并以下配置（复制到其他业务项目时，同步修改服务名、`--repo` 与 `cwd`）：

```json
{
  "mcpServers": {
    "ai-loop": {
      "command": "C:\\Users\\小晓\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
      "args": [
        "-X", "utf8", "-B",
        "C:\\Users\\小晓\\Desktop\\双驱闭环\\tools\\ai_loop\\bridge.py",
        "--repo", "C:\\Users\\小晓\\Desktop\\双驱闭环",
        "--stdio"
      ],
      "cwd": "C:\\Users\\小晓\\Desktop\\双驱闭环",
      "env": {
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "CODEX_HOME": "C:\\Users\\小晓\\.codex"
      },
      "enabledTools": [
        "dispatch",
        "poll",
        "wait",
        "verify_and_report",
        "review",
        "pause",
        "resume",
        "status",
        "ensure_worktree",
        "bind_session",
        "handoff_session",
        "integrate_approved"
      ]
    }
  }
}
```

- 刷新后确认暴露上述 12 个工具；**`recover`、`worktree-clean` 与任意 Shell 绝不在 MCP 工具列表中**。
- 当底座代码（`tools/ai_loop/*.py` 或 `policy.json`）更新后，`status` 会自动返回 `stale_code: true` 并在中文摘要最前方提示“请先在 Antigravity 刷新 MCP”。
- `policy.json` 中的 `notifications` 字段控制 Windows 原生提示音与气泡通知开关（默认 `enabled: true`，单测默认无该字段故自动静音；亦可临时设环境变量 `AI_LOOP_DISABLE_NOTIFY=1` 关闭）。

## 2. 命令行备选与人工恢复（`worktree.ps1`）

`tools/ai_loop/worktree.ps1` 兼容 Windows PowerShell 5.1 与 PowerShell 7，默认工位名为 `work`，`-SessionId` 直接接受纯 UUID 或整条 `codex://threads/<UUID>` 链接：

```powershell
Set-Location 'C:\Users\小晓\Desktop\双驱闭环'

# 查看中文状态摘要与原始 JSON
.\tools\ai_loop\worktree.ps1 -Action status

# 创建 / 绑定 / 一键换血（依次执行 handoff → rebind → resume）
.\tools\ai_loop\worktree.ps1 -Action start
.\tools\ai_loop\worktree.ps1 -Action bind -SessionId 'codex://threads/<UUID>'
.\tools\ai_loop\worktree.ps1 -Action swap -SessionId 'codex://threads/<新 UUID>' -Reason '长上下文换血'

# 触发安全熔断（HALTED）后：先在 Codex 点击停止并人工核查工作区与报告，再执行恢复
.\tools\ai_loop\worktree.ps1 -Action recover

# 复用重置或彻底清理工位（均要求无活动轮次、工作区干净且无未合并提交）
.\tools\ai_loop\worktree.ps1 -Action reset
.\tools\ai_loop\worktree.ps1 -Action clean
```

- 窗口排布仍支持 `-Open` 与 `-Action layout -LeftProcessId <PID> -RightProcessId <PID>`。
- 若需手动验证单测与冒烟：

```powershell
python -X utf8 -B -m unittest discover -s tools/ai_loop/tests -p 'test_*.py'
python -X utf8 -B '.\tools\ai_loop\bridge.py' --repo 'C:\Users\小晓\Desktop\双驱闭环' --call make-smoke
```

## 3. 常见排障

- **`delivery_note` 含 `could not resume thread` 警告**：说明 CLI 未连到独立 daemon，但消息已入队。此时 `poll`/`wait` 会附带 `waiting_hint`、`elapsed_seconds` 与 `remaining_seconds`；请检查右侧 Codex 桌面是否停在审批弹窗或未激活对应线程，点批准/激活即可，勿重复派单。
- **合并冲突（`integrate_approved` 报错）**：工具会自动执行 `cherry-pick --abort` 保持 `main` 干净且无 `CHERRY_PICK_HEAD` 残留，请按报错提示人工处理冲突。
- **过程产物位置**：可信状态与五份轮次产物位于主控 `.ai-loop/runs/<run_id>/`（`round-N-report.md` 已内联执行摘要）。

## 4. 新项目一键接入与跨项目同步（`sync.py`）

```powershell
# 新项目一键初始化（只读预检，退出码 2 表示有缺失）
python -X utf8 -B '.\tools\ai_loop\sync.py' --target-repo '<新项目路径>' --init

# 确认后原子写入底座、模板（含 handoff.md）、补齐缺失的 AGENTS.md / policy.json / .gitignore，并打印 12 工具 MCP 配置片段（绝不覆盖已有项目文件）
python -X utf8 -B '.\tools\ai_loop\sync.py' --target-repo '<新项目路径>' --init --apply

# 后续版本升级同步（仅同步底座与可选全局 Skill，保留项目自有 AGENTS.md 与 policy.json）
python -X utf8 -B '.\tools\ai_loop\sync.py' --target-repo '<业务项目路径>' --global-skill-dir '<全局技能目录>' --apply
```
