# STATE — 双桌面接棒摘要

## 读取规则
- 先读取本文件、根 AGENTS.md 和当前仓库状态。
- 本文件不是日志，也不是已验收的证据。
- 只保留目标、契约、已踩坑和下一步。
- 目标 150～200 行；硬上限 200 行。
- 不粘贴代码、长日志、完整 Diff 或聊天记录。
- 更新时删掉已失效事项，保持信息可信。

## 项目目标
- 项目：<当前项目名称>（双桌面 AI 工作流基础设施）。
- 当前业务应用：尚未建立。
- 当前交付：Antigravity 指挥 + Codex 桌面执行。
- 所有临时产物保存在 .ai-loop/。
- 业务技术栈和业务测试：待真实项目接入。
- 未接入前不得假定 npm、pytest 或 Go 测试入口。

## 架构职责
- Antigravity：需求拆解、范围划定、审查与交接。
- Codex 桌面：只执行当前任务单。
- Python 桥接：投递、状态、硬校验、测试、快照。
- 主工作区：可信工具与策略的来源。
- 隔离 Worktree：业务代码执行区。
- 两端同时打开相同的执行 Worktree。
- Codex 不修改可信工具与策略。
- Antigravity 不获得 Shell 执行权限。

## 运行平台
- 操作系统：原生 Windows。
- 桥接语言：Python 3.12 标准库。
- 辅助入口：Windows PowerShell 5.1 / PowerShell 7。
- 无第三方 Python 依赖。
- 不把 WSL 的 HOME 与 Windows 会话目录混用。
- CODEX_HOME 应指向已核验的 Windows 数据目录。
- CLI 已核验版本：0.169.1。
- Antigravity 已核验版本：2.36.0。

## 固定接口
- dispatch：投递后返回 run_id。
- poll：立即返回当前状态。
- wait：最多等待 15 秒。
- verify_and_report：启动后台验收后返回。
- review：approve、retry 或 halt。
- pause：阻止新派发。
- resume：恢复普通暂停。
- status：查看绑定和活动轮次。
- 不接受 command、shell、cwd 或任意 env 参数。
- 手工配置、绑定、恢复不属于 MCP 工具。

## 会话绑定契约
- Session 必须是专用桌面会话 UUID。
- 不向正在搭建控制器的会话自投递。
- 同一时间只允许一个活动轮次。
- 会话 ID 在任务、信号、可信状态中一致。
- 队列成功不代表桌面开始执行。
- 必须核验当前会话能访问目标 Worktree。
- 换会话后必须重新绑定（干净重绑或暂停后带改动 handoff 重绑）。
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
- 字段：task_sha256、result_sha256。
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
- WAITING：已入队，等待桌面信号。
- READY：信号已核验。
- VERIFYING：宿主测试与报告处理中。
- PASSED：机械检查通过，等待审查。
- FAILED：本轮失败，可由审查端决定重试。
- APPROVED：审查通过；不等于已合并。
- RETRY：允许相同 task_id 的下一轮。
- HANDOFF：人工暂停交接，保留半成品等待新会话接棒。
- HALTED：停止，必须人工处理。
- 第三轮仍失败立即 HALTED。
- 连续两轮近似错误立即 HALTED。
- code 模式零改动立即 HALTED。
- smoke 允许零改动，但禁止业务改动。
- 越界、异常信号或超时立即转人工。

## 留痕与集成契约
- 每轮保留 task、result、test.log、diff.patch、report。
- 可信主目录另存一份轮次产物。
- checkpoint 位于 refs/ai-loop/checkpoints/。
- checkpoint 不移动执行分支 HEAD 或用户暂存区。
- 越界时不把违规内容纳入 checkpoint。
- 不自动推送、合并、强制重置或删除 Worktree。
- 集成前由人工核对 Diff 和宿主测试报告。
- 未确认集成前保留 Worktree 与证据。

## 已踩坑
- Windows 中文用户名本身就会影响路径输出。
- Git 默认可能引用中文路径；必须关闭 quotepath。
- check-ignore 不支持 literal pathspec magic。
- MCP 同步等待长测试会触发客户端超时。
- queue --resume 失败也可能返回零退出码。
- 旧 .done 不能根据存在性直接判定完成。
- Windows 后台进程未退出时文件可能仍被占用。
- 最终状态只能在报告等产物全部落盘后发布。

## 上下文与费用
- Codex 当前模型：unknown，按桌面实际值更新。
- Codex token/费用：unknown，记录来源后再填写。
- Antigravity 当前模型：unknown，独立维护。
- Antigravity token/费用：unknown，独立维护。
- 不把两端消耗当成一个上下文窗口。
- 压缩阈值：依据实际模型窗口和价格边界。
- 主策略：子任务验收合并后双端新会话。
- 中途压缩：仅用于保留单个复杂任务的连续性。

## 下一步清单
- [ ] 两端打开同一个执行 Worktree。
- [ ] 绑定专用 Codex 桌面 UUID。
- [ ] 完成真实 desktop-smoke 并保存报告。
- [ ] Antigravity 挂载 MCP，核验工具清单。
- [ ] 禁止 Antigravity command(*)，仅授权本桥接工具。
- [ ] 选择半自动或已授权范围内的自动模式。
- [ ] 接入业务项目时补充真实测试白名单。
- [ ] 每个子任务审查后由人工决定集成。
- [ ] 集成后双端新会话并更新本文件。
