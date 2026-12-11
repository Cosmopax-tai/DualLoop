# 双桌面 AI 协作：操作与排障手册

本手册面向人工操作与排障；AI 端硬规则见 [AGENTS.md](../AGENTS.md)，指挥编排流程见 [指挥 Workflow](../.agents/workflows/ai-loop.md)。

## 前置环境与工作模式

- **环境要求**：原生 Windows、Python 3.12（仅标准库）、Git、原生 Windows `codex.exe`（支持 `codex queue --thread <UUID> --message <TEXT>` 与 `--resume`）以及 Antigravity 与 Codex 桌面客户端；链路不经过 WSL，不要把 WSL 的 `HOME` 与 Windows `CODEX_HOME` 混用。
- **两种启动模式**：
  - **严格隔离模式（默认）**：由人工执行初始化脚本，Antigravity 全程禁用 `command(*)`、仅使用 MCP 工具。
  - **受审批代办初始化模式（可选）**：仅在初始化/绑定阶段由人工逐条审批运行 `worktree.ps1` 与 `bridge.py --call bind`，绑定完成后立即切回纯 MCP 控制。

## 1. 创建固定 Worktree 槽位（仅做一次）

```powershell
Set-Location 'C:\Users\小晓\Desktop\焚决'
& '.\tools\ai_loop\worktree.ps1' -Action start -Name work
```

- 推荐只建一个固定名称的 Worktree（如 `.ai-loop\worktrees\work`），在 Codex 桌面**只添加这一次项目**，以后无需删目录重加项目（`-Open` 可辅助拉起双端窗口；`-Action layout` 可分屏）。
- 兼容 Windows PowerShell 5.1 与 PowerShell 7。

## 2. 绑定专用 Codex 桌面会话（一行命令完成）

1. 在 Codex 桌面该固定项目下**新建空白聊天**，权限设为 **工作区写入（workspace-write）**（切勿使用 `unrestricted`、`disabled` 或完全访问；新版本桌面的 `managed` 仅在 restricted 写入范围限于当前 Worktree 与标准临时目录时才被接受）。
2. 发送一句只读消息保存权限，从会话链接 `codex://threads/<UUID>` 复制 UUID，直接执行（脚本仅以只读方式核验 `CODEX_HOME` 会话索引与 `state_*.sqlite`，绝不修改数据库）：

```powershell
& '.\tools\ai_loop\worktree.ps1' -Action bind -Name work -SessionId '<替换为专用桌面 UUID>'
```

- 如需手写 JSON 传参，也兼容原写法：`python -X utf8 -B '.\tools\ai_loop\bridge.py' --repo 'C:\Users\小晓\Desktop\焚决' --call bind --request '.\.ai-loop\bind.json'`。

## 3. 注册 Antigravity MCP 与权限开关

在 Antigravity 的 MCP 配置文件 `mcpServers` 中合并以下配置（复制到其他业务项目时，同步修改服务名、`--repo` 与 `cwd`）：

```json
{
  "mcpServers": {
    "ai-loop": {
      "command": "C:\\Users\\小晓\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
      "args": [
        "-X", "utf8", "-B",
        "C:\\Users\\小晓\\Desktop\\焚决\\tools\\ai_loop\\bridge.py",
        "--repo", "C:\\Users\\小晓\\Desktop\\焚决",
        "--stdio"
      ],
      "cwd": "C:\\Users\\小晓\\Desktop\\焚决",
      "env": {
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "CODEX_HOME": "C:\\Users\\小晓\\.codex"
      },
      "enabledTools": ["dispatch", "poll", "wait", "verify_and_report", "review", "pause", "resume", "status"]
    }
  }
}
```

- 刷新后确认仅暴露上述 8 个工具。
- Antigravity 权限配置中禁用 `command(*)`、仅允许 `mcp(ai-loop/*)`，并保留源码只读与当前 Worktree 下 `.ai-loop/requests/`、`STATE.md` 的写入权限（`Deny` 优先于 `Allow`，勿先禁 `mcp(*)`）。

## 4. 验证底座与首轮无害冒烟

```powershell
python -X utf8 -B -m unittest discover -s tools/ai_loop/tests -p 'test_*.py'
python -X utf8 -B '.\tools\ai_loop\bridge.py' --repo 'C:\Users\小晓\Desktop\焚决' --call make-smoke
```

- `dispatch` 同时兼容主控 `.ai-loop/` 与当前绑定 Worktree 的 `.ai-loop/requests/`（相对路径优先匹配主控 `.ai-loop/`，未找到时回退匹配绑定 Worktree 的 `.ai-loop/requests/`）。
- 投递、等待、验收与审查流程按 [指挥 Workflow](../.agents/workflows/ai-loop.md) 执行。亦可由人用 CLI 逐条调用：`--call <工具名> --request <JSON参数文件>`。
- 接入业务项目后，由人工审查并扩展 [policy.json](../tools/ai_loop/policy.json) 的固定测试 `argv` 白名单。

## 5. 暂停、恢复与常见排障

- **过程产物位置**：可信状态与五份轮次产物位于主控 `.ai-loop/runs/<run_id>/`（`round-N-report.md` 已内联执行摘要，超长截断并标明原件路径）；测试日志末尾保留上限由 `policy.json` 的 `log_tail_bytes` 控制。
- **长上下文半途暂停换血（保留未合并半成品）**：
  1. 人工在后台看到“长上下文”时通知 Antigravity `pause`（如右侧仍在运行则点击 Codex 停止），Antigravity 将进度与半成品状态更新进 `.ai-loop/STATE.md`。
  2. 若存在未结束轮次，执行 `handoff` 安全归档（若检测到越界改文件会自动转为 `HALTED`）：
     ```powershell
     & '.\tools\ai_loop\worktree.ps1' -Action handoff -Name work -Reason '长上下文暂停换血'
     ```
  3. 在 Codex 同一个固定项目下新建空白聊天（`workspace-write` + 一句只读消息），用 `-Action rebind` 带半成品改动切换绑定并恢复：
     ```powershell
     & '.\tools\ai_loop\worktree.ps1' -Action rebind -Name work -SessionId '<新会话 UUID>'
     & '.\tools\ai_loop\worktree.ps1' -Action resume
     ```
  4. Antigravity 使用 `prompt-teacher` 与 `.ai-loop/STATE.md` 生成接棒任务单派发给新会话继续。
- **`delivery_note` local daemon 警告**：若 `poll`/`wait` 或 `state.json` 的 `delivery_note` 出现 `Warning: message was queued, but could not resume thread ...: start a local daemon or specify a server with --remote`（此时返回也会附带 `waiting_hint`、`elapsed_seconds` 与 `remaining_seconds`），表示 CLI 未连到独立 daemon，但消息已入队，**通常不影响 Codex 桌面端自动消费**。若长时间停在 `WAITING` 且 Worktree 无动作，请检查右侧 Codex 桌面是否停在权限审批弹窗或未激活对应线程，在桌面点击批准/激活即可，不要重复派单。
- **熔断恢复（`recover`）**：确认先在 Codex 桌面停止任务并检查工作区与报告后，执行人工恢复：

```powershell
'{"acknowledgement":"I stopped the desktop task and inspected the worktree"}' | Set-Content -Encoding utf8 '.\.ai-loop\recover.json'
python -X utf8 -B '.\tools\ai_loop\bridge.py' --repo 'C:\Users\小晓\Desktop\焚决' --call recover --request '.\.ai-loop\recover.json'
```

  恢复会保留历史记录、清除绑定并保持暂停状态；须更换干净 Worktree 并重新绑定后再调用 `resume`。

## 6. 手工集成与收尾清理

- 安全 `checkpoint` 保存在本地 `refs/ai-loop/checkpoints/<run_id>`，不移动工作分支 `HEAD`。
- 审查 `APPROVED` 且主分支工作区干净后，由人工二选一集成（切勿混用）：
  - 集成快照：`git -c core.quotepath=false cherry-pick <已批准的checkpoint提交SHA>`
  - 分支合并：在执行分支提交审查通过的文件后人工合并。
- 确认集成完毕且保存 `.ai-loop/STATE.md` 后，可按需要**复用固定槽位**或**安全清理 Worktree 与同名分支**（两者均要求无活动轮次、工作区干净且无未合并提交）：

```powershell
# 方式一：复用固定 Worktree 槽位（推荐：合并回 main 后将工作区拉齐到最新 main，保留 Codex 已加好的项目目录，随后新建空白聊天并 `-Action bind`）
.\tools\ai_loop\worktree.ps1 -Action reset -Name work

# 方式二：彻底清理 Worktree 与 ai-loop/<任务名> 分支（也支持仅清理手工删目录后遗留的孤立分支）
.\tools\ai_loop\worktree.ps1 -Action clean -Name work
```

- 收尾后遵循 [AGENTS.md](../AGENTS.md) 的换血铁律：双端均开新会话重读状态并重新绑定。

## 7. 跨项目与全局 Skill 同步核查

底座更新后，可通过只读校验与显式同步命令避免业务项目或全局技能目录漏同步（默认仅 `--check` 只读审计，不修改 `AGENTS.md`、`policy.json` 与 `.ai-loop/`）：

```powershell
# 只读核对差异（有漂移时退出码为 2）
python -X utf8 -B '.\tools\ai_loop\sync.py' --target-repo '<业务项目路径>' --global-skill-dir '<全局技能目录>'

# 确认后执行原子覆盖（仅同步底座引擎、模板、测试与工作流/Skill）
python -X utf8 -B '.\tools\ai_loop\sync.py' --target-repo '<业务项目路径>' --global-skill-dir '<全局技能目录>' --apply
```
