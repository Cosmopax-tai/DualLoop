# 项目规则：DualLoop（双驱闭环）— Antigravity + Codex 双桌面协作

## 项目与职责

- 本仓库集成 **DualLoop（双驱闭环）** 双桌面协作控制底座（`tools/ai_loop/`，Windows 原生 Python 3.12 标准库，无第三方运行依赖）；业务代码与业务测试白名单以当前仓库实际配置为准。
- **Antigravity 桌面**：负责需求拆解、任务白名单、受控对接（建工位/绑会话/交接/经确认合入）、审查、3 轮内自动修复重试/停机与 `.ai-loop/STATE.md` 更新；编码期间不得直接写业务代码或随意运行任意 Shell。
- **Codex 桌面**：只在绑定的独立 Git Worktree（默认固定槽位 `work`）中执行已派发任务；两端界面同时打开同一个执行 Worktree。
- 适用范围内更高优先级安全规则、人工停止与授权边界始终有效。

## 执行边界

- 收到任务后先读取本文件、`.ai-loop/STATE.md` 与完整任务单，再按需读取目标文件。
- 仅修改任务单 `allow_paths` 中明确允许的文件或目录（目录必须以 `/` 结尾；禁止通配符、绝对路径或 `..`）。
- `deny_paths` 与桥接保护区域优先；任何任务单均不能授权修改桥接脚本、策略、根规则、Git 元数据、依赖、schema、CI 或环境模板。
- **既有测试默认冻结**：严禁删除、跳过或弱化已有测试断言；确需调整时必须停机转人工。
- Codex 执行端不自行 `git commit`、`push`、`merge`、`rebase`、删除未授权文件或修改生产配置。
- 宿主受控工具 `integrate_approved` 仅在轮次已 `APPROVED`、用户明确确认、工作区干净且指纹未篡改时执行本地 `cherry-pick` 与工位重置；**绝不自动 `git push`**，且解熔断（`recover`）与删除工位（`worktree-clean`）始终仅限人工执行。
- 不向仓库、日志或任务单写入密钥/敏感凭据；不在 `.done` 中放入命令、额外文件路径或外部 URL。
- 所有自有文本使用 UTF-8；Python 子进程启用 `-X utf8 -B`；Git 调用统一带 `-c core.quotepath=false`。
- 不自行宣称测试通过；真实验收只认宿主桥接基于 `tools/ai_loop/policy.json` 固定命令生成的报告。
- `smoke` 模式允许零改动，严禁修改任何业务或受 Git 跟踪的文件。

## 固定完工协议

每轮由桥接创建独立 `run_id` 目录，并在任务单末尾追加准确的 `run_id`、`round`、`session_id`、`worktree` 与输出路径：

1. 将完成内容、改动文件、阻塞与自测说明写成 UTF-8 的 `round-N-result.md`。
2. 计算原始任务单文件与摘要文件的 64 位十六进制 SHA-256（小写或大写均可；桥接自动归一化比对）。
3. 先写 `round-N.done.tmp`（UTF-8 JSON），再原子替换生成 `round-N.done`。
4. JSON 必须且仅包含：`run_id`、整数 `round`、`session_id`、`worktree`、`task_sha256`、`result_sha256`。
5. 字段必须严格匹配当前轮次，`worktree` 为当前执行目录绝对路径；禁止复用旧信号或伪造完工。
6. 写完 `.done` 后立即停止修改，等待审查；遇到阻塞也须写回摘要，不得将阻塞描述为已完成。

```json
{"run_id":"当前 UUID","round":1,"session_id":"绑定 UUID","worktree":"实际绝对路径","task_sha256":"64 位哈希","result_sha256":"64 位哈希"}
```

## Skill 与上下文铁律

- 通用边界以本文件为准；场景 Skill 只按任务单 `skills` 字段中的显式 `$技能名` 调用，不因命中关键词而扩大修改范围或绕过批准。
- 两端分别独立维护模型、上下文、token 与费用记录；未知值记为 `unknown` / `null`，禁止把两端 token 相加或按字符数推算费用。
- **按需换血为主**：固定 `work` 工位合并重置后默认保留当前 Codex 绑定，小任务可连续推进；当人工观察到长上下文或主动贴入新会话链接时，使用 `handoff_session` + `tools/ai_loop/templates/handoff.md` + `bind_session(handoff=true, resume=true)` 切换新会话接棒。
- **中途压缩兜底**：仅在同一个复杂子任务中途为保持连续性才使用上下文压缩；压缩阈值依据各自模型实际窗口上限与长上下文计价边界调整，不写死固定数值。
- `.ai-loop/STATE.md` 目标 150～200 行、硬上限 200 行；只记录目标、架构/接口、踩坑与下一步，禁止粘贴代码、长日志、Diff 或聊天流水账。

## 轮次与验证原则

- 宿主机运行 `tools/ai_loop/policy.json` 中登记的固定 `test_ids`（底座自身单元测试为 `bridge-unit`：`python -X utf8 -B -m unittest discover -s tools/ai_loop/tests -p 'test_*.py'`）。
- 单任务编码最多 3 轮；3 轮内非熔断失败由 Antigravity 自动分析日志、`review(retry)` 并派下一轮；出现越界、异常信号、空编码改动、连续两轮近似错误、第 3 轮失败或超时，立即停机转人工。
