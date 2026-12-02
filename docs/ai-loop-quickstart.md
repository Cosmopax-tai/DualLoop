# 双桌面 AI 工作流：一页操作手册

当前只有工作流工具，没有业务应用；真实测试白名单目前仅 `bridge-unit`。支持两种启动模式：**严格隔离模式（默认）** 下初始化命令由人执行，Antigravity 严格禁用 `command(*)`、仅调用 MCP；若采用 **受审批代办初始化模式**，仅在初始化/绑定阶段由人逐条审批运行 `worktree.ps1` 与 `bridge.py --call bind`，绑定完成后立即切回纯 MCP 控制。

## 1. 创建隔离 Worktree，两端打开相同目录

```powershell
Set-Location 'C:\Users\小晓\Desktop\焚决'
& '.\tools\ai_loop\worktree.ps1' -Action start -Name desktop-smoke
```

已有该 Worktree 时不要重复创建。打开 **`C:\Users\小晓\Desktop\焚决\.ai-loop\worktrees\desktop-smoke`**，Antigravity 左侧、Codex 桌面右侧。可加 `-Open` 打开应用；Windows 下 `codex app` 可能只提示路径，仍需在桌面选择该目录。使用 Windows `Win+左/右` 分屏，或给辅助脚本 `-Action layout -LeftProcessId <Antigravity主窗口PID> -RightProcessId <Codex主窗口PID>`；不会自行选择其他窗口。

## 2. 绑定专用桌面会话

从桌面会话链接 `codex://threads/<UUID>` 提取 UUID。新建空白会话，不向当前控制器会话自投递。将以下内容存为 `.ai-loop\bind.json`（UTF-8）：

```json
{"worktree":"C:\\Users\\小晓\\Desktop\\焚决\\.ai-loop\\worktrees\\desktop-smoke","session_id":"替换为专用桌面 UUID"}
```

```powershell
python -X utf8 -B '.\tools\ai_loop\bridge.py' --repo 'C:\Users\小晓\Desktop\焚决' --call bind --request '.\.ai-loop\bind.json'
```

绑定核对 Windows `CODEX_HOME` 中的会话索引，并以只读方式核验当前安装版本的会话数据库：cwd 必须对应执行 Worktree，sandbox_policy 必须为 workspace-write，额外 writable_roots 不得指向执行区外。派发前会再次核验，元数据不可读时拒绝运行。脚本不修改会话数据库。

新版桌面的 `managed` 权限格式也受支持：仅接受 restricted 文件系统配置，写入范围限于当前 Worktree 和标准临时目录；不会把整个 `managed` 类型直接当成安全。

在 Codex 桌面把专用会话的权限改为“工作区写入 / workspace-write”，不要使用 unrestricted、disabled 或完全访问模式。若旧会话无法更改目录，在该 Worktree 下新建会话并重新取 UUID；“提示词里写了目录”不等于会话已切换。让会话保存一次权限设置后再绑定。若数据库格式升级导致核验失败，先更新适配器，禁止手改数据库绕过。

## 3. 在 Antigravity 注册 MCP

打开 Antigravity 的 MCP 管理 → 配置文件，将下列 **`ai-loop` 项合并进已有 `mcpServers`**，不要覆盖其他服务。以下路径已按本机环境填写：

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

刷新 MCP，确认只有以上八个工具。Antigravity 2.36 的权限配置中拒绝 `command(*)`，仅允许 `mcp(ai-loop/*)`；保留源码读取及当前 Worktree 下 `.ai-loop/requests/`、STATE 的写入权限，拒绝业务文件直接写入。`Deny` 优先于 `Allow`，不要同时拒绝 `mcp(*)` 再尝试例外放行。关闭其他能执行命令的 MCP 工具。权限配置必须在应用中实际启用；Workflow 文案本身不构成隔离。

## 4. bridge-unit + 无害 desktop-smoke

```powershell
python -X utf8 -B -m unittest discover -s tools/ai_loop/tests -p 'test_*.py'
python -X utf8 -B '.\tools\ai_loop\bridge.py' --repo 'C:\Users\小晓\Desktop\焚决' --call make-smoke
```

使用返回的 `task_path`（或写到当前绑定 Worktree 的 `.ai-loop/requests/<task-id>.md`；`dispatch` 同时兼容主控目录 `.ai-loop/` 与当前绑定 Worktree 的 `.ai-loop/requests/`，相对路径优先匹配主控 `.ai-loop/`，未找到时匹配当前绑定 Worktree 的 `.ai-loop/requests/`）和已绑定的 UUID 调用 MCP `dispatch(task_path, round=1, session_id)`。记录 `run_id` 后按任务规模等待：短任务或冒烟可直接用 `wait(run_id, seconds=10)` / `poll` 短轮询，较长编码任务在确认进入 `WAITING` 后可用 2～5 分钟定时检查减少轮询开销；READY 后调用 `verify_and_report(run_id)`，继续短轮询等待报告。**投递和验收调用都会立即返回，不会同步等待几分钟。**

PASSED 后检查报告、宿主测试退出码、Diff 为空及 checkpoint，再调用 `review(run_id, decision="approve", note="已审查")`。这才算无害冒烟通过。单元测试用的模拟传输不能代替桌面冒烟。`.done` 必须匹配本轮 run_id、round、session_id、Worktree、任务与结果哈希；“文件存在”不算完成。

也可以由人使用 CLI：每个工具都对应 `--call <工具名> --request <JSON参数文件>`，不在终端拼接长任务文本。

## 5. 日常模式、暂停与故障

显式调用 `/ai-loop` Workflow，或新版入口 `/ai-loop-controller`（Codex 中使用 `$ai-loop-controller`）。Skill 只引用同一套 Workflow，并关闭 Codex 隐式调用；在 Antigravity 中也按显式触发约定使用。默认半自动：每轮看报告后由人确认审查决定。仅用户明确授权的子任务才全自动；MCP 的能力不因模式切换而改变。最多三轮、重复错误、空编码改动、越界均熔断。业务代码加入后，人工审查并扩展 `tools/ai_loop/policy.json` 的固定 argv；不向 MCP 增加 command 参数。

随时调用 `pause`，并在 Codex 桌面按停止；`resume` 只解除普通暂停。排查 `.ai-loop/runs/<run_id>/`：可信状态和完整轮次产物在主目录，桌面副本在执行目录的同名子目录（`round-N-report.md` 已内联执行摘要正文，超长时截断并注明原件路径）。日志按测试保留末尾 64 KiB；每个测试最多由策略决定运行时长。未知 token/费用保留 null，不能从字符数冒充真实费用。

若 `state.json` 的 `delivery_note` 出现 `Warning: message was queued, but could not resume thread ...: start a local daemon or specify a server with --remote`，表示 CLI 未连到独立 local daemon，但消息已写入该线程队列。**实测通常不影响 Codex 桌面端自动消费该消息**；若持续停在 `WAITING` 且执行目录长时间无动作，请查看右侧 Codex 桌面窗口是否停在权限审批弹窗或未激活，必要时在桌面点击进入对应线程窗口确认/批准即可，不要仅因该警告而重复派单。

熔断后先停止桌面任务、检查报告和工作区。人工确认恢复时，向 `--call recover` 传入 `{"acknowledgement":"I stopped the desktop task and inspected the worktree"}`。恢复保留历史、清除绑定并保持暂停，必须换干净 Worktree、重新绑定后再 resume；绝不自动回退文件或重置 Git。

## 6. 收尾、集成与双端换血

checkpoint 位于 `refs/ai-loop/checkpoints/<run_id>`，是本地快照，不移动工作分支 HEAD 或暂存区；越界轮次只保存安全基线。审查后由人选择提交 Worktree 改动或集成安全 checkpoint，不自动 merge/push。清理前先保存 `.ai-loop/STATE.md` 与证据，确认 Worktree 干净，再由人执行 `git -c core.quotepath=false worktree remove '<准确 Worktree 路径>'`；不加 `--force`。

手工集成示例：在主分支确认工作区干净且报告已批准后，运行 `git -c core.quotepath=false cherry-pick <已批准的checkpoint提交SHA>`；出现冲突立即停下处理。也可以在执行分支提交审核过的具体文件，再人工合并该分支。不要同时采用两种集成方式，不要把失败轮次当成可合并结果。

独立子任务验收合并后，两端都新建会话，读取更新后的 STATE（150～200 行、最多 200 行）和仓库现状，重新绑定 UUID。**新会话换血是主策略**；中途自动压缩仅是应急，阈值随各自实际模型窗口和长上下文计价边界调整，分别记录两端消耗。

接口只做本地请求。若 Codex 桌面等待权限审批，由人处理；不关闭审批、不启动 CLI agent 冒充桌面，也不伪造完工文件。
