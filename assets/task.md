# task.md — Loop 契约（intent + spec + plan 三合一）

> **用途**：这是本次 loop 的**契约文件**，在 loop 启动前由人（或人监督下的 agent）填写。
> 它回答三个问题：**为什么做**（intent）、**做成什么样**（spec）、**打算怎么改**（plan）。
> 它和 `done.criteria.md` 一起构成 loop 的不可变契约——**loop 运行中（status=running）二者均不得修改**。
> init 时其 sha256 已写入 `checkpoint.json` 的 `contracts` 字段；`verify_done.sh` 每次运行前校验 hash，
> `protect_contracts.py` hook 在写入瞬间拦截。要改契约：停 loop → decisions.log 写 ADR →
> 手动更新 checkpoint.contracts 的 hash → resume。
>
> 为什么需要它：loop 结束后（无论成败），你必须能回答"当初约定的是什么、为什么、范围在哪"。
> 只有一个 `<TASK_DESCRIPTION>` 字符串，loop 跑完后审计无从下手——decisions.log 记录中途决策，
> 但不记录前置约束。本文件就是那个前置约束。

---

## 意图（为什么做这个 loop）

<!-- 用提出者自己的话。不要求正式语言。2-5 句。
     示例："pay-service 在重试下会重复扣款，上个月出了 3 起工单。这个 loop 要让 charge 端点幂等。" -->
<一句话到几句话：今天做不到什么、谁受影响、更好是什么样>

## 明确不做什么

<!-- 范围的另一半。防止 loop 运行中 scope 蔓延时没有对照基准。
     示例："不动 refund 端点；不换 ORM；不引入新依赖" -->
- <不做的事 1>
- <不做的事 2>

## 约束（不可违反的护栏）

<!-- 预算、技术约束、政策约束。预算三项会同步进 checkpoint.max_budget，这里写任务特有约束。
     示例："禁止删 migration 文件"、"外部 API 只能调 stripe v3"、"schema 变更必须走 ADR" -->
- <约束 1>
- <约束 2>

## 范围（计划改动的文件）

<!-- 点名这个 loop 预期会改的文件/目录。verify_done.sh 会拿实际 diff 与此清单对账：
     计划外文件被改 → SCOPE WARNING（可见但不自动 FAIL，由人/evaluator 判断是否正当）；
     清单内文件一个没动 → 提示计划可能没执行。 -->
- `<path/to/file1.py>`
- `<path/to/dir2/>`

## 成功标准

<!-- 指向 done.criteria.md，不在这里重复阈值。只补 done.criteria 表达不了的语义性标准。
     示例："重放同一 idempotency key 返回首次结果而非新扣款" -->
- 见 `.scratch/<FEATURE>/done.criteria.md`（QUANTITY + QUALITY 双维度）
- <补充的语义性标准>

## 批准

<!-- 谁接受这份契约、什么时候。一人公司填自己。 -->
- 提出者：<name>
- 接受者：<name>（可以同一人）
- 日期：<YYYY-MM-DD>
