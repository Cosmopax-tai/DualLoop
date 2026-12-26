# STATE — 双桌面接棒摘要

## 读取规则
- 先读取本文件、根 AGENTS.md 和当前仓库状态。
- 本文件不是日志，也不是已验收的证据。
- 只保留目标、契约、已踩坑和下一步。
- 目标 150～200 行；硬上限 200 行。
- 不粘贴代码、长日志、完整 Diff 或聊天记录。
- 更新时删掉已失效事项，保持信息可信。

## 项目目标
- 项目：<当前项目名称>（基于 DualLoop / 双驱闭环基础设施）。
- 当前业务应用：尚未建立。
- 当前交付：Antigravity 指挥 + Codex 桌面固定工位执行（零敲命令对接）。
- 所有临时产物保存在 .ai-loop/。
- 业务技术栈和业务测试：待真实项目接入。
- 未接入前不得假定 npm、pytest 或 Go 测试入口。

## 架构职责
- Antigravity：需求拆解、受控对接、自动巡检、审查与交接。
- Codex 桌面：只执行当前任务单，固定添加单一常驻 work 工位。
- Python 桥接：投递、状态、硬校验、测试、快照与确认后本地合入。
- 主工作区：可信工具与策略的来源。
- 隔离 Worktree：业务代码执行区（默认槽位 work）。
- 两端同时打开相同的执行 Worktree。
- Codex 不修改可信工具与策略。
- Antigravity 不获得任意 Shell 执行权限。

## 运行平台
- 操作系统：原生 Windows。
- 桥接语言：Python 3.12 标准库。
- 辅助入口：Windows PowerShell 5.1 / PowerShell 7（默认 -Name work）。
- 无第三方 Python 依赖。
- 不把 WSL 的 HOME 与 Windows 会话目录混用。
- CODEX_HOME 应指向已核验的 Windows 数据目录。
- 通知：policy.json notifications 开关控制 Windows 原生提示音与气泡。

## 固定接口（12 个受控 MCP 工具）
- dispatch：投递后返回 run_id。
- poll：立即返回当前状态（含 waiting_hint 与计时）。
- wait：最多等待 15 秒（派发后先短等 5 秒查首帧）。
- verify_and_report：启动后台验收后返回。
- review：approve、retry 或 halt。
- pause / resume：暂停与恢复普通暂停。
- status：返回绑定、stale_code 代码过期自检与中文摘要。
- ensure_worktree：幂等创建或复用固定工位（默认 work）。
- bind_session：支持整条 codex://threads/ 链接并强制校验权限。
- handoff_session：安全归档半成品供长上下文换血接棒。
- integrate_approved：经确认后 cherry-pick 进干净 main 并重置工位（不 push）。
- 不接受 command、shell、cwd 或任意 env 参数。
- recover（解熔断）与 worktree-clean 仅限人工 CLI。

## 会话绑定契约
- Session 必须是专用桌面会话 UUID（或整条 codex://threads/ 链接）。
- 不向正在搭建控制器的会话自投递。
- 同一时间只允许一个活动轮次。
- 会话 ID 在任务、信号、可信状态中一致。
- 队列成功不代表桌面开始执行；首帧 5 秒检测未唤醒及时提醒。
- 必须核验当前会话能访问目标 Worktree 且为 workspace-write。
- 合并重置后默认保留绑定，人工喊长上下文换血时再切新会话。
- 不使用 codex exec 代替桌面验收。

## 任务单契约
- task_id：独立子任务的稳定名称。
- round：从 1 连续递增，最大 3。
- run_id：每轮新建的唯一 UUID。
- mode：code 或 smoke。
- allow_paths：明确文件或以 / 结尾的目录。
- deny_paths：额外禁止的文件或目录。
- test_ids：只能选择可信策略中现有 ID。
- skills：显式的 $技能名；不需要则为空。
- 同轮相同请求重试保持幂等。
- 同轮改任务单会被拒绝。

## 完工信号契约
- 摘要：round-N-result.md，UTF-8。
- 信号：round-N.done，UTF-8 JSON。
- 先写临时信号，再原子替换。
- 字段：run_id、round、session_id、worktree。
- 字段：task_sha256、result_sha256（64 位十六进制，大小写兼容）。
- 不得添加命令、URL 或任意文件路径。
- 写完 .done 后立即停止修改。
- .done 只表示交回控制权，不表示验收通过。
- 哈希与唯一标识用于防残留和意外篡改。
- 本地文件信号不是独立密码学身份认证。

## 边界与测试契约
- 测试前、每条测试后都核对变更。
- 已跟踪、暂存、未跟踪文件都要覆盖。
- 路径列表以 NUL 分隔并严格 UTF-8 解码。
- 所有 Git 调用添加 core.quotepath=false。
- 禁止目录穿越、符号链接和 junction。
- 禁止执行端自行移动 HEAD 或提交。
- 既有测试默认冻结，不能删除或弱化。
- 根规则、桥接、策略、依赖和 CI 为保护区域。
- 测试结果由宿主进程退出码决定。
- 退出码非零或超时都不是通过。
- 日志保留末尾关键内容，并标明截断。
- Python 子进程启用 UTF-8。

## 状态与熔断契约
- DISPATCHING：后台投递中。
- WAITING：已入队，等待桌面信号（常规 5 分钟定时巡检）。
- READY：信号已核验。
- VERIFYING：宿主测试与报告处理中。
- PASSED：机械检查通过，等待审查。
- FAILED：本轮失败；3 轮内非熔断由 AI 自动重试。
- APPROVED：审查通过；等待用户确认后调用 integrate_approved。
- RETRY：允许相同 task_id 的下一轮。
- HANDOFF：人工暂停交接，保留半成品等待新会话接棒。
- HALTED：停止，必须人工执行 worktree.ps1 -Action recover。
- 第三轮仍失败或连续两轮近似错误立即 HALTED。
- code 模式零改动立即 HALTED。
- smoke 允许零改动，但禁止业务改动。
- 越界、异常信号或超时立即转人工。

## 留痕与集成契约
- 每轮保留 task、result、test.log、diff.patch、report。
- 可信主目录另存一份轮次产物。
- checkpoint 位于 refs/ai-loop/checkpoints/。
- checkpoint 不移动执行分支 HEAD 或用户暂存区。
- 越界时不把违规内容纳入 checkpoint。
- integrate_approved 仅接受 confirm=true、APPROVED 且主分支干净，冲突自动回滚，绝不 push。
- 集成前向用户汇报改动要点与 Diff 摘要。
- 半途换血遵循 tools/ai_loop/templates/handoff.md。

## 已踩坑
- Windows 中文用户名本身就会影响路径输出。
- Git 默认可能引用中文路径；必须关闭 quotepath。
- check-ignore 不支持 literal pathspec magic。
- MCP 同步等待长测试会触发客户端超时。
- queue --resume 失败也可能返回零退出码。
- PowerShell Get-FileHash 默认大写 SHA-256，校验端归一化处理。
- 改完桥接代码不刷新 MCP 会跑旧代码；status 已提供 stale_code 自检。
- 删目录不删 ai-loop/* 分支会导致同名重建失败，应使用 worktree clean/reset。

## 上下文与费用
- Codex 当前模型：unknown，由人工观察桌面状态判断是否长上下文。
- Codex token/费用：unknown，人工喊停时记录交接状态。
- Antigravity 当前模型：unknown，独立维护。
- Antigravity token/费用：unknown，独立维护。
- 不把两端消耗当成一个上下文窗口。
- 主策略：固定 work 工位默认保留绑定，人工喊长上下文时再按模板换血。

## 下一步清单
- [ ] 两端打开同一个执行 Worktree（默认 work）。
- [ ] 在 Codex 桌面新建空白聊天并将链接贴给 Antigravity 完成 bind_session。
- [ ] 完成首轮冒烟验证并保存报告。
- [ ] 核对全局 mcp_config.json 已更新为 12 个受控工具。
- [ ] 禁止 Antigravity command(*)，仅授权本桥接工具。
- [ ] 接入业务项目时补充 tools/ai_loop/policy.json 真实测试白名单。
- [ ] 确认合并前核对改动要点与宿主报告。
