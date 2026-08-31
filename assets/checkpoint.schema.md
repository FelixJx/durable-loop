# checkpoint.json 字段说明

> 本 schema 描述 contract 谱系模板。Felix 谱系脚本（durable_loop_checkpoint.py 等）运行时还会写额外字段：`run_id` / `verify_history` / `converge_k` / `reset_every_n` / `no_progress_limit` / `strict_guard` / `evolution_trend` / `last_reflect_in` 等——两套字段互不冲突，同一 checkpoint 可共存。

| 字段 | 类型 | 必填 | 更新时机 | 说明 |
|---|---|---|---|---|
| `feature` | string | ✓ | fresh start | 对应 .scratch/<feature>/ 目录名，跨 loop 全局唯一 |
| `iteration` | int | ✓ | 每轮 +1 | 已完成轮次（0=尚未跑过任何完整轮） |
| `phase` | string | ✓ | 每轮开头 | planning / executing / verifying / paused / completed / failed |
| `started_at` | ISO 8601 | ✓ | fresh start | 首次启动时间，resume 时不变，用于算 hours 预算 |
| `last_updated` | ISO 8601 | ✓ | 每轮末尾 | 本次写 checkpoint 的时刻 |
| `last_action` | string | ✓ | 每轮末尾 | 最近一次具体动作的可读描述（thrashing 相似度比较 + session.log 追溯用） |
| `last_result` | string | ✓ | 每轮末尾 | 上次动作结果摘要+证据路径（失败也要记） |
| `cumulative_state` | object | ✓ | 每轮末尾 | 嵌套 object，包含 decisions_made / artifacts_produced / metrics_snapshot / facts_discovered |
| `budget_used` | object | ✓ | 每轮末尾累加 | {tokens, dollars, iterations} 三维度各自独立计算 |
| `max_budget` | object | ✓ | fresh start | {tokens, dollars, iterations, hours} 硬护栏上限，超 80% 告警，超 100% 停止 |
| `status` | string | ✓ | 每轮末尾 | fresh / running / paused_for_approval / over_budget / thrashing / completed / failed |
| `resume_from` | string | ✓ | 每轮末尾 | 下一轮第一步要做什么的具体指令。crash 恢复后 agent 读完即知道干啥 |
| `idempotency_keys` | array | ✓ | 每次副作用前查重+执行后追加 | 已执行的副作用 key 列表，命中则 skip 不重放 |
| `thrashing_counter` | int | ✓ | 每轮重算 | 连续 N 轮 last_action 与历史相似度 >0.9 的计数，达 3 则 thrashing 停止 |
| `contracts` | object | ✓（v3） | loop 启动时锁定；仅 ADR 流程可改 | 契约防篡改锁：`locked`（bool，loop 启动后置 true）、`task_md_sha256`、`done_criteria_sha256`（两份契约文件的内容 hash）、`locked_at`。verify_done.sh 每次运行前校验，protect_contracts.py hook 写入时拦截 |

### 关键设计约束

- **原子写入**：写 `checkpoint.json.tmp` 再 `mv` 覆盖，防写一半 crash 损坏
- **契约锁定（v3）**：loop 启动（status 从 fresh → running）时，agent 把 task.md 与 done.criteria.md 的 sha256 写入 `contracts` 并置 `locked=true`。此后 verify_done.sh 运行前先校验 hash，不匹配即 TAMPERED（VERDICT: NOT DONE）。合法修改路径：停 loop → decisions.log 写 ADR（改什么、为什么）→ 手动更新 hash → resume
- **resume vs fresh 判断**：文件不存在 或 status == "fresh" → fresh start；status in {running, paused_for_approval, failed, over_budget, thrashing} → resume；status == completed → 跳过（注意：必须用 `paused_for_approval`，不是 `paused`——prompt 和 schema 全程统一此枚举值，否则会落入 fresh-start 丢 state）
- **budget 三维度独立**：dollars / tokens / iterations 各自算 frac，取最大值判超限（防只设 iteration 不设 dollars 时护栏失效）
- **thrashing 阈值**：cosine/token-overlap >0.9 累计，连续 3 轮即停
