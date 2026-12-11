```json
{
  "task_id": "replace-with-unique-subtask-name",
  "mode": "code",
  "allow_paths": ["src/example.py"],
  "deny_paths": [],
  "test_ids": ["bridge-unit"],
  "skills": []
}
```

# 目标

写清楚当前子任务的业务目标；`test_ids` 只能填写当前仓库 `tools/ai_loop/policy.json` 中已登记的测试 ID。

# 必要上下文

列出 STATE 和相关源码路径、接口约定，不复制大段代码。

# 允许修改与禁止区域

JSON 清单是机器边界。目录必须以 / 结尾。不修改桥接/策略/规则、既有测试、依赖、schema 或 CI。

# 验收

列出可观察行为、异常路径与边界。这里只能选择已登记的 test_ids。

# Skill

需要时在 skills 数组显式填入 "$技能名"，同时说明使用目的；没有则保持空数组。

# 完工

按桥接追加的本轮协议写摘要和 .done，然后停止修改；不得自行宣布验收通过。
