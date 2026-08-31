---
name: durable-loop
description: Scaffold and run long-running autonomous loops that survive crashes, stay within budget, and converge verifiably — supplying the state persistence, crash recovery, machine-verifiable convergence, budget guardrails, hash-locked task contracts, frozen test baselines, and an independent diff-bound judge quorum (completed≠merged terminal protocol) that Claude Code's built-in /loop lacks. Ships two paths: a deterministic Workflow orchestration (v4, generator/evaluator separation is structural) and the /loop driver-prompt path (v3, for cross-session and cross-machine scheduling). Use when the user wants to make, design, or start a long-running loop that runs for hours unattended; wants an agent to drive a goal to completion autonomously with minimal human involvement; build an autonomous or self-improving loop; prevent a loop from running away and burning money, losing state on crash, editing the tests that check it, gaming or loosening its own acceptance criteria, forging its own approval, or merging its own diff; needs persistence, resume, contract integrity, or audit trail that /loop alone cannot do; or is running long-horizon research, continuous monitoring, or self-improving iteration tasks. Includes empirical A/B evidence and task-triage guidance for when NOT to use the full protocol.
---

## 何时触发

用户想做一个长时间自动运转的 loop（跑几小时、跨 crash、有预算上限、能验收是否真完成），或抱怨 /loop 重启就失忆 / 烧钱 / 不收敛。`/loop` 只是调度层；本 skill 补它缺失的状态持久化、恢复、收敛校验、预算护栏。

## 任务分流（先判断要不要用本 skill）

**为什么要分流**：30 个真实 LLM run 的 A/B 实验（opus 级 + haiku 级各组，证据见 `benchmarks/scorecards/`）显示——在「单会话、小范围、测试套件完整可见」的任务上，全套协议 vs 纯自评 **双方均 5/5 真收敛、0 false-done，NO_ADVANTAGE_DETECTED**；全套协议只贡献 12–21% 的时间开销，正确性 0 增益，opus 与 haiku 均如此。原因：测试套件本身就是完整 spec，现代模型逐条心算即可真收敛，「30% 完成度就声明 done」的前提在这个尺度上不出现。（同一管线在 mock 对照中能检出 A1 false-done 4/5 vs A2 0/5、TREATMENT_BETTER_SIGNIFICANT——「无差异」不是管线失灵，是任务饱和。）

| 判断维度 | 小任务（不要走全套协议） | 全套协议的价值象限 |
|---|---|---|
| 时程 | 单会话、预计 <30min | 长时程多小时任务 |
| 中断风险 | 无（一口气跑完） | 需要跨 crash 恢复 |
| 上下文 | 小范围，不会漂移 | 有上下文漂移风险（长会话/多轮 reset） |
| 模型 | 前沿模型 | 弱模型（z.ai/GLM 等第三方部署） |
| 验收条件 | 完整且机器可见（如测试套件就是完整 spec） | 不完整或含糊，需要外部 evaluator 门控 |

- **命中左列全部** → 直接裸做，或轻量 verify：只在结束时跑一次 `scripts/verify_done.sh` 做终验。全套协议在此象限是纯开销。
- **命中右列任意一条** → 走完整工作流（下方 step 1 起）。
- **分流判断不确定时按全套走**——宁可付 12–21% 开销，不赌 false-done。

## 核心理念

长时间自动运转需要四件套：**调度 + 状态持久化 + 恢复 + 边界控制**。`/loop` 只解决第一件。本 skill 用 8 个维度补足其余：每轮写 checkpoint.json、task.md+done.criteria.md 双契约 hash 锁定、QUANTITY+QUALITY 双维度机器验收、三道预算护栏、定期 full context reset、副作用幂等+重试、HITL 危险操作拦截、append-only 可观测日志、按时间尺度选调度模式。裸 `while` + 内存 state 是反模式——crash 即失忆。

三条不能破的规则（对齐 SDLC 三铁律）：
1. **写代码的上下文不能批准自己的代码**——generator/evaluator 分离 + evaluator 输入隔离（只给 diff+契约，不给 actor 推理轨迹）+ **裁决走 `record_judge.py`，绑定当前工作树指纹**（先骗到批准再改代码 → 裁决自动失效）+ 合并权限在人。
2. **修代码的 agent 不能改检查它的东西**——**两条都要，缺一不可**：
   - **测试文件**：`lock_contracts.py` 在启动前冻结全部既有测试的 sha256，`protect_tests.py` 拦写入，`verify_done.sh` 兑底。新增测试永远放行（加测试是加强检查），task.md「范围」显式点名的测试路径豁免。
   - **验收标准**：task.md / done.criteria.md 运行中 hash 锁定，`protect_contracts.py` 拦 + verify 兑底。
   > v3 只做了后者却宣称满足本条——这是错的。`pytest --cov-fail-under=80` 这种条件下，改测试到变绿完全不碰契约文件。v4 补齐了前者。
3. **loop 可以一路做到合并闸门，但过不去**——终态协议：completed ≠ merged，diff 必须走 PR + 干净上下文评审 + 人批准。

## 两条路径：先选路，再进工作流

| | **v4 Workflow 路径**（默认首选） | **v3 /loop 路径** |
|---|---|---|
| 入口 | `workflows/durable-loop.workflow.js` | `assets/loop-driver-prompt.md` 喂给 `/loop` |
| 编排 | JS 确定性控制流 | 模型遵守 9 段提示词 |
| generator/evaluator 分离 | **结构性**：actor / verifier / judge 是三组独立 `agent()`，上下文物理隔离 | 靠提示词嘱咐 + 脚本兜底 |
| JUDGE 通道 | JS 返回值，actor 够不到，**伪造无从谈起** | 落盘文件 + 角色门 + 指纹绑定（可威慑、可取证，非不可能） |
| 上下文管理 | 每轮 `agent()` 天然全新上下文，**无需 reset** | 每 5 轮手动 full reset + handoff.md |
| thrashing | JS 算 token 重叠度，确定性；打转时**自动换方案**而非停机 | 模型自评相似度，触发即停 |
| 崩溃恢复 | `resumeFromRunId` + journal.jsonl | checkpoint.json |
| 适用时程 | 单次长跑（小时级） | **跨 session / 跨机器 / 跨天**（Desktop Scheduled Tasks、Cloud Routines、GitHub Actions） |
| 人类介入 | 全程一次：最后的合并闸门 | 同左，外加 HITL 断点 |

**选路规则**：需要跨 session 持久或定时唤醒 → v3；一口气跑到收敛 → v4。**判断不确定时选 v4**——它把四个软约束变成了结构事实，不依赖模型自觉。

v4 启动（`goal` 必填，其余可省）：

```
Workflow({ scriptPath: "~/.claude/skills/durable-loop/workflows/durable-loop.workflow.js",
           args: { feature: "<name>", goal: "<一句话目标>", projectDir: ".",
                   maxIterations: 12, judges: 2 } })
```

它自己完成：目标反推契约 → 独立 critic 攻击收敛条件（防"自己给自己划一条脚踝高的及格线"）→ 锁契约+冻测试 → 迭代 → 独立验收 → 三镜头评审 → 归档备 PR。**停在合并闸门。**

## 工作流（v3 /loop 路径；v4 由脚本自动执行下列各步）

1. **选调度模式**。按时间尺度决策：

   | 时间尺度 | 调度方式 | 适用任务类型 | 备注 |
   |---|---|---|---|
   | <5min（min 级） | `/loop <interval>` (session 内) | 迭代优化/代码重构/调研 | z.ai/GLM 环境固定 cron 一律用 **240s**，**不要 300s** |
   | <5min（min 级） | 事件驱动（watch/MCP stream） | **监控/告警/CI 轮询**（优先于 cron，省 token） | z.ai 下绕过 polling 成本劣势 |
   | hours、本地依赖 | Desktop Scheduled Tasks (`~/.claude/scheduled_tasks/`) | 跨 session 的长程任务 | 跨 session 持久 |
   | days、无本地依赖 | Cloud Routines | 跨机器/无本地文件依赖 | Anthropic 托管，1h 最小间隔 |
   | >7 天 | GitHub Actions 触发 CLI | 长期无人值守 / CI 集成 | 每次启动新 session |

   z.ai/GLM 硬约束：第三方 provider cache TTL=5min，**300s 落在 cache 边界上每次 iteration 都 miss，成本翻倍**。监控类任务优先事件驱动（watch/MCP stream），绕过 polling。

2. **初始化状态目录**。运行 `bash <skill>/scripts/init_loop.sh <feature> [project_dir] [--force]`，生成 `.scratch/<feature>/` 下完整 scaffold（task.md / checkpoint.json / done.criteria.md / handoff.md / tasks.jsonl / decisions.log / session.log / intermediate/ / dead_letter/ / traces/）。该脚本幂等，并会把两份契约文件的 sha256 种入 checkpoint.contracts。

3. **写任务契约并锁定**。填 `.scratch/<feature>/task.md`（意图为什么做 / 明确不做什么 / 约束 / 范围计划改哪些文件——它是 loop 尺度的 intent+spec+plan 三合一，loop 跑完后审计全靠它）；改写 `.scratch/<feature>/done.criteria.md`：必须是 **QUANTITY + QUALITY 双维度同时为真**（如"测试全绿 AND coverage>=80% AND mypy clean AND 每个测试类测不同 module 防止 `assert True` gaming 单一条件"）。**loop 启动前跑 `python3 <skill>/scripts/lock_contracts.py <feature> [project_dir]`**——它把两份契约的 sha256 写入 checkpoint.contracts 置 locked=true，**同时把项目里全部既有测试文件的 sha256 冻结为基线**（`contracts.tests.frozen`）。此后运行中：改契约 = 篡改（protect_contracts.py 拦写入，verify_done.sh 校验 hash 拒判）；改既有测试 = 篡改（protect_tests.py 拦写入，verify_done.sh 校验基线拒判）；**新增测试文件永远放行**。task.md「范围」节里显式点名的测试路径自动豁免——这就是"本 loop 的任务就是写测试"的正当出口，而且豁免写在被锁的契约里，actor 无法中途给自己开。契约脚本会拒绝锁定仍是模板占位的文件（没填的契约 = 没有验收基准）。要改契约先停 loop、写 ADR 到 `decisions.log`、`lock_contracts.py --relock`（无 ADR 直接拒绝）、再 resume。**generator 与 evaluator 强制分离**——actor 写代码、`scripts/verify_done.sh` 判定，绝不 let model 自评 done（Huang 判据：纯内在 self-correction 让 model 在 ~30% 完成度就声明 done）。evaluator 的输入只有 diff + task.md + done.criteria.md，**不给它 session.log 和 actor 的推理轨迹**（盲点会传染）。

4. **设三道预算护栏**。在 checkpoint.json 的 `max_budget` 字段填三个上限：**硬 iteration 上限**、**$/token 预算**、**thrashing 阈值**（连续多轮动作 cosine 相似度 >0.9 即停）。Revenium 案例 11 天烧 $47K 是无预算上限的反例。

5. **用 loop-driver-prompt 驱动**。把 `assets/loop-driver-prompt.md` 的占位符（`<FEATURE>` `<TASK_DESCRIPTION>` `<MAX_ITERATIONS>` `<BUDGET_DOLLARS>` `<MAX_HOURS>` `<RESET_EVERY_N>`，通常 N=5）替换后，整段喂给 `/loop <interval> "<prompt>"`。这份 prompt 内建了 9 段逐步约束（含终态协议），loop 单元每轮被唤醒时严格按它执行。

6. **每轮例行**。loop 单元每一轮：(a) 开头读 checkpoint 判断 resume vs fresh start；(b) 查预算护栏，超 80% 警告、超 100% dump 到 `final_state.json` 停止；(c) 执行本轮动作（每个副作用带 idempotency key + 退避 1/2/4/8s 最多 5 次 + 永久错误不重试走 `dead_letter/` DLQ）；(d) **跑 `bash scripts/verify_done.sh <feature>` 评估收敛**，actor 不得自评；(e) 末尾**原子写入 checkpoint.json**（iteration+1、phase、budget_used、status、resume_from）；(f) append 一行到 `session.log`：`{timestamp,iteration,action,observation,budget}`。要求能从 log 重建过去 24h 所有 agent 行为，否则只是 call LLM 的 shell script。

7. **每 N 轮 full context reset**。每 `RESET_EVERY_N`（通常 5）轮，把**约束类事实**（当前目标、已完成步骤、不变量、已否决方案、下一轮必须遵守的事）写到 `.scratch/<feature>/handoff.md`，归档旧版本到 `.scratch/handoff_archive/iter_<N>.md`，然后触发 `/context-restore` 或 strategic-compact 做 full reset，新 /loop 从 handoff 重建 minimal context。**不要用 semantic summary 压缩**——它会丢"为什么否决方案X"这类约束，导致 reset 后重复踩坑。Ralph Loop 实测 90 分钟退化成 tunnel vision。大输出 offload 到 `.scratch/intermediate/` 防爆 context。

8. **危险操作走 git-guardrails-claude-code**。push --force / reset --hard / clean -fd / branch -D 等危险 git 操作交给已有的 `git-guardrails-claude-code` skill 拦截，**本 skill 不重写**。关键节点（合并、发布、删除数据）写 `.scratch/<feature>/pending_approval.json` 触发 HITL breakpoint（checkpoint.phase=paused）。

9. **装自动化 hook 套装（强烈推荐，治本）**。durable-loop 把实例诊断发现最易失约的软约束升级成 hook 强制——agent 想偷懒都偷不了。装 5 个 hook（全部 fail-open，无 active loop 时不干预其他 session）：

   | hook 脚本 | 事件 | 强制什么 | 替代的软约束 |
   |---|---|---|---|
   | `scripts/durable_loop_observe.py` | PostToolUse | 每个工具调用自动 append 命令级 session.log | "agent 每轮记得写 session.log"（实测最易失约） |
   | `scripts/durable_loop_checkpoint.py` | Stop | 读 transcript 统计 token 写 budget_used + 检测 Write/Edit/git 副作用更新 idempotency_keys + 算 hours | "agent 每轮累加 budget + 记 idempotency key" |
   | `scripts/check_budget.py` | PreToolUse (Bash) | 超 100% 预算 exit 2 阻断工具调用 | 预算硬护栏（v1 已有） |
   | `scripts/protect_contracts.py` | PreToolUse (Write\|Edit) | 运行中改 task.md / done.criteria.md 且内容实际变化 → exit 2 阻断（内容不变的重写放行） | "运行中不得改收敛条件"（v2 时代是纯嘱咐，实测可被绕过） |
   | `scripts/protect_tests.py`（v4 新增） | PreToolUse (Write\|Edit) | 运行中改动**冻结基线里的既有测试文件** → exit 2 阻断；新增测试文件、范围内豁免路径、内容不变的重写一律放行 | "修代码的 agent 不能改检查它的测试"（v3 完全缺失——契约锁根本管不到测试文件） |

   五个 hook 共用同一 discover 逻辑（cwd 下单一 `.scratch/<feature>/` 自动识别），互不冲突：observe 只 append session.log，checkpoint 是**唯一**写 checkpoint.json 的（原子 tmp+mv），check_budget 只读，protect_contracts 只管两个契约文件，protect_tests 只管 `contracts.tests.frozen` 里的路径。两个 protect 都只在 loop 活跃且写入会实际改变内容时拦截。

   > **本仓库谱系说明（contract-layer 分支）**：check_budget 的预算阻断在 Felix/Windows 谱系曾被有意移除（纯质量收敛）；本分支保留完整功能但接线由部署侧 settings.json 决定——不装 PreToolUse(Bash) hook 即为纯质量收敛模式。去留裁决见 PR 清单。

   **合并步骤**：优先用 harness 内置 `/update-config` skill；否则手工 **append** 到 `~/.claude/settings.json`（保留现有 security-scan/format/context-tracker 等条目，不覆盖整个数组）。四条分别 append 进对应的 PreToolUse/PostToolUse/Stop 数组：

   ```
   PreToolUse(Bash):   { "matcher": "Bash", "hooks": [{"type":"command","command":"python3 \"$HOME/.claude/skills/durable-loop/scripts/check_budget.py\""}]}
   PreToolUse(W/E):    { "matcher": "Write|Edit", "hooks": [{"type":"command","command":"python3 \"$HOME/.claude/skills/durable-loop/scripts/protect_contracts.py\""}]}
   PreToolUse(W/E):    { "matcher": "Write|Edit", "hooks": [{"type":"command","command":"python3 \"$HOME/.claude/skills/durable-loop/scripts/protect_tests.py\""}]}
   PostToolUse:        { "hooks": [{"type":"command","command":"python3 \"$HOME/.claude/skills/durable-loop/scripts/durable_loop_observe.py\""}]}
   Stop:              { "hooks": [{"type":"command","command":"python3 \"$HOME/.claude/skills/durable-loop/scripts/durable_loop_checkpoint.py\""}]}
   ```

   （PostToolUse/Stop 不加 matcher = 匹配所有工具；check_budget 只拦 shell，protect_contracts 只拦文件写入。）

10. **终态协议（completed ≠ merged）**。loop 进入终态后必做：归档审计（finalize_loop.sh）→ diff 开 PR（分支保护）→ 干净上下文评审 → 人批准合并 → 教训回流 learnings.md。详见下方「终态协议」节。

   **多 feature 并存**：四个 hook 在 cwd 检测到多个 `.scratch/<feature>/` 时静默 fail-open（避免误伤）。多 loop 并行需指定 feature 时设 `DURABLE_LOOP_FEATURE=<feature>`。

## 8 要素速查表

| 要素 | 为什么 | 实现指向 |
|---|---|---|
| 外部状态持久化 | crash 即失忆是裸 while 的反模式，checkpoint 是恢复唯一事实来源 | `assets/checkpoint.json` + 每轮末尾原子写 |
| 机器可验收敛 | model 自评 done 在 ~30% 就声明完成，必须 generator/evaluator 分离 | `assets/done.criteria.md` + `scripts/verify_done.sh` |
| 契约不可变（v3） | actor 运行中改宽自己的验收标准 = 自己给自己判卷，嘱咐挡不住，必须 hash 锁 + hook 拦 | `assets/task.md` + checkpoint.contracts + `scripts/protect_contracts.py` |
| 测试基线冻结（v4） | 光锁契约挡不住"改测试到变绿"——`pytest` 变绿完全不需要碰契约文件。测试是唯一不被 actor 假设污染的证据，必须在开跑前定格 | `scripts/lock_contracts.py`（冻结）+ `scripts/protect_tests.py`（拦）+ `verify_done.sh` 基线校验（兜底） |
| 独立评审通道（v4） | v3 的 `JUDGE: PASS` 是 decisions.log 里一行纯文本，没人校验来源——actor 一条 echo 就完成自我批准。裁决必须绑定被评的那份代码 | `scripts/record_judge.py`（角色门 + 工作树指纹绑定）+ `verify_done.sh --judges N` 法定人数闸门；v4 workflow 路径里裁决是 JS 返回值，actor 够不到 |
| 终态协议（v3） | completed ≠ merged，写代码的 loop 没有途径批准自己的代码；审计轨迹必须进 git 才能存活 | `scripts/finalize_loop.sh` + PR + 干净上下文评审 |
| 三道预算护栏 | 无上限会像 Revenium 案例 11 天烧 $47K | `assets/checkpoint.json` 的 `max_budget` + `scripts/check_budget.py` |
| 上下文管理 | 不 reset 90 分钟退化 tunnel vision，semantic summary 丢决策约束 | `assets/handoff.md` + 每 5 轮 reset + `.scratch/intermediate/` |
| 重试+幂等 | 95% 单步可靠性端到端只剩 60%，无幂等 key 会重复扣款/发邮件 | `assets/loop-driver-prompt.md` 的退避段 + `.scratch/dead_letter/` |
| HITL breakpoint | 关键节点必须人工把关危险操作 | 复用 `git-guardrails-claude-code` skill + `.scratch/pending_approval.json` |
| 可观测 | 无 append-only 日志就无法复盘 agent 行为 | `.scratch/session.log`（每轮 append）+ `.scratch/traces/` |
| 三层调度选型 | min/hours/days/>7天需不同调度机制，错选会丢 session 或烧钱 | 上方决策表 + `assets/loop-driver-prompt.md` 的间隔说明 |

> **哪些要素已经不靠自觉了**（按强制力排序，别把软约束当硬护栏用）：
> - **hook 强制（v3/v4）**：状态持久化（checkpoint.py Stop）、预算护栏（check_budget.py PreToolUse）、重试幂等（checkpoint.py 检测副作用）、可观测（observe.py PostToolUse）、契约不可变（protect_contracts.py）、**测试基线（protect_tests.py，v4）**——6 个要素，见工作流 step 9。
> - **脚本确定性兜底**：收敛判定（verify_done.sh，含契约 hash + 测试基线 + judge 法定人数三道闸门）。
> - **v4 workflow 路径里额外变成结构事实**：generator/evaluator 分离、上下文管理、thrashing 检测——它们在 v3 里是提示词软约束。
> - **仍是软约束**：HITL 断点、调度选型。这两项没被绕过的后果可控，故未升级。
>
> **JUDGE 通道的诚实边界**：v3 的 `JUDGE: PASS` 纯文本行零校验，是真漏洞，v4 已换成 `record_judge.py` 的角色门 + 工作树指纹绑定。但在单机、agent 持有 shell 的前提下，这是**威慑 + 取证，不是不可能**——actor 仍可 `export DURABLE_LOOP_ROLE=evaluator` 自签，只是这一步会被 observe hook 记进 session.log，且伪造必须是 verify 之前的最后一个动作（之后任何一次改码都让裁决失效）。**要真正杜绝就走 v4 workflow 路径**：那里裁决是独立 `agent()` 的返回值，不落在 actor 能碰的通道上。

## 终态协议：completed ≠ merged（第 10 步，不能省）

Loop 收敛只是机器说"达标"，不等于产出进入主线。写代码的 loop 没有任何途径批准自己的代码（同 session 既实现又评审，盲点是共享的）。终态后必做：

1. **归档审计**：跑 `bash scripts/finalize_loop.sh <feature>` —— 把 task.md / done.criteria.md / decisions.log / final_state.json / session.log / judge/ 从 .scratch/（易失，通常被 gitignore）归档到 `loops/<feature>/`（git tracked），生成 loop-report.md（迭代数、预算利用率、verify 次数、**diff 绑定的 JUDGE 裁决**、测试基线是否生效、终态检查单），并把 task.md **投影**成 `intent.md` / `spec.md` / `plan.md` 三个文件。
   > 投影的原因：SDLC 产物链靠**文件名**识别（`check_chain.py` 认 intent/spec/plan），而 task.md 是三合一，v3 归档出来的文件名一个都不匹配——一次跑完的 loop 在链检查器眼里完全不存在。投影不是补写历史：每一行都来自那份已 hash 锁定的契约，且带 provenance 标注，原件同目录归档。**提交历史就是审计轨迹**——前提是轨迹活得下来，且被工具看得见。
2. **diff 开 PR**：分支保护，无直推 main 路径。
3. **评审用干净上下文**：新 session，输入只有 diff + task.md + done.criteria.md。不给它 session.log / actor 推理轨迹。
4. **合并权限在人**（代码所有者）。loop 可以把 PR 照看到全绿，最后一下不属于它。
5. **教训回流**：本次 run 的 pitfall（thrash 模式 / DLQ 错误 / verify 反复 FAIL 点 / 评审驳回理由）append 到 `loops/learnings.md`，下次 init 时作为 handoff.md 忠告节的种子——**教训变下一轮的约束**。
   > 边界说明：本 skill 只做到"教训沉淀成文本约束"。playbook Stage 4.2 说的"每次事故变一条永久 eval"需要一套跑得起来的 eval 套件，那属于 `ai-native-sdlc` 的职责，不在本 skill 范围内。别把 learnings.md 当 eval 套件用。

## 与 ai-native-sdlc 的分工

如果 `ai-native-sdlc` skill 也可用，两者是**上下游关系，不是替代关系**：

| | 本 skill | ai-native-sdlc |
|---|---|---|
| 管的事 | 单个长任务的自动收敛（过程内） | 想法→生产→回流的全生命周期（阶段间） |
| 关键产物 | task.md / checkpoint / done.criteria / session.log | intent.md / spec.md / plan.md / PR / 事故记录 |
| 覆盖范围 | loop 启动→终态 | Stage 1-6 全链 |

**接法**：ai-native-sdlc 的 spec.md 批准后，若该改动需要长时自动迭代，压缩成 task.md 启动本 skill 的 loop；loop 终态后走本 skill 的终态协议（第 10 步），diff 回到 ai-native-sdlc 的 Stage 5 评审部署。task.md 是 spec.md 的 loop 尺度投影；本 skill 的 loop-report.md 和终态 PR 是 Stage 5 评审的输入。

**两条链在 git 里真的对得上**（v4 起）：`finalize_loop.sh` 把 task.md 投影成 `loops/<feature>/{intent,spec,plan}.md`，跑 `python3 <ai-native-sdlc>/scripts/check_chain.py <项目目录>` 能看到该 loop 是一条 `present: [intent, spec, plan]`、`missing: []` 的完整链，plan.md 带 `## 改动的文件` 节所以 drift 检测也生效。v3 归档的文件名一个都不匹配链检查器的模式，那时的"对接"只存在于本文档的措辞里。

## z.ai/GLM 硬约束

> ⚠️ **第三方 provider 始终 5min cache TTL，无法启用 1 小时 cache。**
>
> - **调度间隔务必 <5min，用 240s 不用 300s**。300s 落在 5min cache 边界上，每次 iteration 都 cache miss，成本翻倍。
> - **监控类 loop 优先事件驱动**（watch/MCP stream），绕过 polling——polling 在短 TTL 下成本劣势最大。
> - `/loop` 只做 <5min 级；hours/days 用 Desktop Scheduled Tasks 或 Cloud Routines。

## 反模式 TOP 5

> 适用范围：分流后确认走全套协议的价值象限任务。饱和小任务（spec 完整可见、单会话可完成）上"自评 done"实测不构成反模式——见「任务分流」节。

1. **裸 while + 内存 state**——crash 即失忆，恢复只能从头跑。后果：几小时工作丢失。
2. **done 靠 model 自评**——actor 在 ~30% 完成就声明 done。后果：任务假装完成，实际未收敛。
3. **无预算上限**——loop 失控持续烧 token。后果：Revenium 式 11 天 $47K。
4. **单一收敛条件**（只看"测试通过"）——被 `assert True` gaming。后果：质量维度塌陷，测试假绿。
5. **持续 session 不 reset**——不归档 context，90 分钟退化 tunnel vision。后果：后期迭代质量断崖。
6. **运行中改宽收敛条件/任务范围**（v3 新增）——"嘱咐 agent 别改"挡不住，必须 hash 锁 + hook 拦。后果：验收标准被静默稀释，verify 全绿只是假象。
6b. **只锁契约不冻测试，然后声称满足"不能改检查它的测试"**（v4 新增，v3 自身踩过的坑）——契约锁管的是 done.criteria.md，`pytest` 变绿完全不需要碰它。后果：actor 删掉失败的测试/加 skip 标记，两个契约 hash 完好无损，verify 报 DONE。必须冻测试基线。
6c. **把 `JUDGE: PASS` 写成一行没人校验来源的日志文本**（v4 新增，v3 自身踩过的坑）——写代码的一方一条 `echo >>` 就完成了自我批准，规则一在实现层敞开。裁决必须绑定被评的那份代码，且走 actor 够不到的通道。
7. **loop 终态后直接把 diff 推上主线**（v3 新增）——写代码的上下文没有途径批准自己的代码。后果：盲点共享的"自审"漏掉系统性错误。必须 PR + 干净上下文评审 + 人合并。
8. **审计轨迹留在 .scratch 里就删了**（v3 新增）——.scratch 是易失的运行态目录。后果：loop 跑完后无法回答"当初约定的是什么、谁批准的"。终态必须 finalize 进 git。

## 参考资料

> 本 skill 的方法论深度在 `references/`、模板在 `assets/`、执行器在 `scripts/`，三层 progressive disclosure。

按任务读哪个：

- **启动 loop 前** → `assets/loop-driver-prompt.md`（替换占位符喂给 `/loop`）
- **写任务契约** → `assets/task.md`（意图/不做什么/约束/范围——loop 尺度的 intent+spec+plan）
- **设计收敛条件** → `assets/done.criteria.md`（按任务改写阈值与命令；与 task.md 同为 hash 锁定契约）
- **理解状态 schema** → `assets/checkpoint.json`（空模板，字段语义见 `assets/checkpoint.schema.md`；填好的示例见 `assets/checkpoint.example.json`）
- **规划 context reset** → `assets/handoff.md`（约束类事实清单）
- **理解方法论深度**（9 gap / 8 要素深解 / 反模式完整清单 / z.ai 工程推论）→ `references/methodology.md`
- **选配方骨架**（长程研究 / 持续监控 / 自改进迭代三配方各自的调度+收敛+状态设计）→ `references/recipes.md`
- **全自主跑一个目标（v4 首选）** → `workflows/durable-loop.workflow.js`（Workflow 脚本，`args.goal` 必填；目标自拆 → critic 攻击收敛条件 → 锁契约冻测试 → 迭代 → 独立验收 → 三镜头评审 → 归档备 PR，停在合并闸门）
- **初始化目录** → `scripts/init_loop.sh <feature>`
- **锁契约 + 冻测试基线** → `scripts/lock_contracts.py <feature> [dir] [--relock]`（拒锁模板；--relock 无 ADR 直接拒绝）
- **机械验收 done** → `scripts/verify_done.sh <feature> [dir] [--judges N]`（四道闸门：契约 hash → 测试基线 → 逐条条件 → judge 法定人数；末尾 SCOPE CHECK 对账计划范围）
- **记录独立评审裁决** → `scripts/record_judge.py`（须 `DURABLE_LOOP_ROLE=evaluator`；裁决绑定当前工作树指纹，代码一变即失效）
- **测试文件防篡改** → `scripts/protect_tests.py`（PreToolUse hook，改冻结的既有测试即拦；新增测试放行）
- **预算/thrashing 自动护栏** → `scripts/check_budget.py`（PreToolUse hook，超100%阻断）
- **session.log 自动记录** → `scripts/durable_loop_observe.py`（PostToolUse hook，命令级自动 append）
- **token/幂等/hours 自动同步** → `scripts/durable_loop_checkpoint.py`（Stop hook，读 transcript 写 checkpoint）
- **契约防篡改** → `scripts/protect_contracts.py`（PreToolUse hook，运行中改 task.md/done.criteria.md 即拦；verify_done.sh hash 校验兑底）
- **终态归档+报告** → `scripts/finalize_loop.sh <feature>`（审计轨迹进 git + loop-report.md + 终态检查单）
- **危险 git 操作拦截** → 复用 `git-guardrails-claude-code` skill（不重写）
- **context reset 执行** → 复用 `strategic-compact` / `context-save` / `context-restore` skill
- **质量门** → 复用 `verification-loop` skill
- **有效性证据与自升级闭环**（measure→propose→gate→promote→sediment）→ `references/self-upgrade.md`
- **A/B benchmark**（跑法 / 臂定义 / scorecard）→ `benchmarks/README.md`
