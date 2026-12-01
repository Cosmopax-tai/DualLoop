# 双桌面 AI 工作流：已确认设计

本仓库目前只包含工作流工具，没有业务代码。用户已授权初始化 Git、首次基线提交和无害桌面冒烟。

- Windows 原生 Python 3.12 标准库；不安装根级依赖，不修改全局配置。
- Antigravity 是唯一审查端，Codex 桌面是执行端。可信桥接从主工作区启动，执行端只能写隔离 Worktree。
- 一个本地 stdio MCP 服务提供受限短接口：dispatch、poll、wait（最多 15 秒）、verify_and_report、review、pause、resume、status。
- dispatch 和 verify_and_report 都启动独立后台进程并立即返回；MCP 断线不取消后台任务；同一任务轮次幂等。
- 每轮唯一 run_id；任务、摘要、.done 按 run_id 隔离。校验 round、session_id、任务哈希、结果哈希和 Worktree 路径。
- 所有 Git 调用由一个函数添加 -c core.quotepath=false。文件名以 NUL 分隔、UTF-8 严格解码；子进程不经过 Shell。
- 白名单只接受明确文件或以 / 结尾的目录。禁止路径逃逸、链接、基础设施修改、既有测试变更与未授权删除。
- 测试由宿主运行固定 argv；执行前后检查已跟踪、暂存和未跟踪文件，并检查 HEAD 和可信控制文件。
- 每轮保留 task、result、test.log、diff.patch、report；checkpoint 存在本地 refs/ai-loop/checkpoints/ 下，不移动执行分支 HEAD、不推送。
- 最多 3 轮；连续两轮近似错误、空改动（编码任务）立即熔断。smoke 是单独模式，允许零业务改动。
- 状态机串行执行，同一时刻只允许一个活动轮次。暂停阻止新派发，桌面停止按钮负责中断正在生成的内容。
- .ai-loop/ 保存全部运行时文件、Worktree 和 STATE；不入库。模板与工具入库。
- STATE 目标 150～200 行，硬上限 200 行；两端分别记录上下文和费用，未知数据不推算。
- 每个子任务验收合并后双端开新会话并重新绑定；压缩阈值依模型上下文窗口和价格边界配置。
- 实际桌面冒烟依赖用户提供专用桌面 Session UUID；不得用 CLI exec 或伪造 .done 冒充通过。

方案取舍：选本地 MCP，避免命令字符串授权；不用同步长调用，也不用日志正则判断完成。旧 Antigravity Workflow 保留为显式入口，不自动修改用户 MCP 配置。
