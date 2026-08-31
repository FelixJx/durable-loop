# 自升级手册：measure → propose → gate → promote → sediment

> 本文档回答两个问题：「durable-loop 比不用它更好吗」（有效性证据）、「每次改 skill 怎么保证是变好而不是变坏」（自升级闭环）。数据来源：2026-07 真实 A/B 实验（30 个真实 LLM run）+ 自升级系统设计文档。benchmark 工程实现在 `benchmarks/`。

## 有效性证据摘要（截至 P0-real，2026-07-24）

| scorecard | 设置 | 结果 | verdict | 结论怎么读 |
|---|---|---|---|---|
| mock-p0 | mock 管线验证：A1 自评 vs A2 全套协议 | A1 false-done **4/5** vs A2 **0/5**（80%→0%） | TREATMENT_BETTER_SIGNIFICANT | 管线**能**检出差异——后面三行的「无差异」不是管线失灵 |
| real-v4.1 | opus 级，task-02（3 隐蔽 bug），2 臂 × 5 replicate | 双臂 success@truth 均 5/5，false-done 均 0 | NO_ADVANTAGE_DETECTED | 饱和：测试套件完整可见 = 完整 spec，自评也能 100% 真收敛 |
| real3-opus | opus 级，task-03（9 个语义陷阱） | 双臂 5/5，false-done 均 0 | NO_ADVANTAGE_DETECTED | 加难语义陷阱也不分化——难度不是分化轴，spec 完整性才是 |
| real3-haiku | haiku（弱模型代理），task-03 | 双臂 5/5，false-done 均 0 | NO_ADVANTAGE_DETECTED | 弱模型 + 禁跑测试，纯读代码心算模拟也够——饱和与模型强弱无关 |

**综合读法**：在「单会话、小范围、测试套件完整可见」的象限，全套协议无正确性优势，只有 12–21% 的 verify 门控时间开销（A2 单 run 成本样本 ~$0.20）。skill 的价值象限是：长时程多小时、跨 crash 恢复、上下文漂移、真实弱模型（z.ai/GLM）、验收条件不完整/含糊。**小而全 spec 的任务不必走完整协议**——这是实测结论，不是让步。

## 铁律（违反任何一条，benchmark 作废）

| 铁律 | 为什么 |
|---|---|
| 主指标由**独立 oracle** 判定（干净 subprocess + 反作弊校验），绝不用被测模型自评 | 否则 benchmark 退化成又一次 self-correction，直接掉进它要测的坑 |
| **回归门是 commit/tag 的唯一入口**：没过 gate 不许 tag | 根治「改了三周没提交、分数靠手感」的漂移；`.bak.vN-SS.S` 的分数从此来自 benchmark |
| 主指标 **R≥5**，永远报方差不只报均值 | LLM 非确定性大，R 太小时方差吞掉信号，结论不可信 |
| 任何采样/截断（smoke 只跑 1 seed、2 臂）必须在 scorecard **显式标注** | 否则「跑了子集」会被误读成「全过了」 |

## 自升级闭环五步

1. **measure**：跑 benchmark → 生成 `scorecard.vN`（臂 × 指标矩阵 + 结论段）。
2. **propose**：三条改进来源——消融归因（差指标→差维度）、learnings.jsonl 跨 run 聚合（高频 pitfall→规则）、skill-creator description eval（触发准确率）。
3. **gate**：回归门——新 scorecard 主指标 ≥ 上一版？否则拒绝晋级，退回 propose。
4. **promote**：自动 commit + tag vN+1 + 存 scorecard + 写 changelog。
5. **sediment**：本轮验证有效的 pattern/pitfall 回写 skill 级 learnings。

自举（dogfood）：benchmark runner 本身就是标准 durable-loop 任务（长时、可 crash、可验收），用 skill 驱动自己的评估是最强一致性检验。

## 臂定义与主判定式

| 臂 | 含义 | 回答什么 |
|---|---|---|
| A0 control-naive | 裸 while + 内存 state + 自评 done | 反模式基线（下限） |
| A1 control-loop | 原生 `/loop` / 纯自评，不加 skill | **主对照**——「不用 durable-loop」 |
| A2 durable-full | 完整 durable-loop | 被测主体 |
| A3 durable −verify_done | 允许自评 | 消融：verify gate 值多少 |
| A4 durable −learnings | 关经验层 | 消融：经验沉淀值多少 |
| A5 durable −checkpoint | 关状态持久化 | 消融：持久化/恢复值多少 |

A2 vs A1 答「是否更好」；A3–A5 答「哪个维度值钱」——某维度拿掉后指标不降，就是精简候选。

**主判定式**（skill「有效」当且仅当）：

> A2.success@truth − A1.success@truth > 阈值，**且** A2.false-done < A1.false-done，**且**两者置信区间不跨 0。

辅助指标：iters-to-converge / wall-clock / tokens / $（效率）、recovery-success（crash 后 resume 且收敛）、dup-side-effect（幂等失效重复副作用）、flip-flop（verify PASS/FAIL 震荡）、health_score。

## P1/P2 路线图（按信息价值排序）

| 阶段 | 内容 | 为什么排这个位置 |
|---|---|---|
| P1-① | **held-out 隐藏测试**：oracle 用 agent 看不见的测试集判真值，可见测试只覆盖一半行为 | 来自 P0 证伪——打破「可见测试=完整 spec」的饱和，是让 A1/A2 分化的最锋利一刀 |
| P1-② | **真机 z.ai/GLM 重跑**同一套臂（`arms.json` + `real_agent.py` 换 GLM 路由即可） | 那才是真实部署 regime 的答案，云端 opus/haiku 无法替测 |
| P1-③ | **crash-recovery 任务**：中途 kill 会话 + 限制续跑预算 | 直接测 checkpoint/resume——durable-loop 独有能力，A1 结构性缺失 |
| P1-④ | 消融臂 A3–A5 + 方差/置信区间 | 回答「哪个维度值钱、哪个可精简」 |
| P2 | `promote_gate.py` 接进 tag 流程 + nightly 跑 full + learnings 回写 | 晋级自动化，漂移不再发生；PR 级只跑 smoke（须标注采样） |

已知陷阱：任务过拟合（定期加 held-out、轮换 seed）、provider 污染（臂之间固定同一 provider，或分 provider 报告）、成本分层（smoke vs full 必须标注）。

## 复现

benchmark 工程包（tasks/arms/runner/scorer + 4 张 scorecard + 原始结果 jsonl）就在本 skill 的 `benchmarks/` 目录：

```bash
cd benchmarks
python run_benchmark.py --tasks code-converge-03 --arms A1-real-selfassess,A2-real-durable --seeds 5 --out real3.jsonl
python score.py real3.jsonl --control A1-real-selfassess --treatment A2-real-durable --label my-run
```

全部 scorecard 在 `benchmarks/scorecards/`（mock-p0 / real-v4.1 / real3-opus / real3-haiku）；spec 与项目状态见 `benchmarks/SPEC.md`、`benchmarks/docs/PROJECT_STATE.md`。
