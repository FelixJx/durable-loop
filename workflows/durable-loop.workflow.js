export const meta = {
  name: 'durable-loop',
  description: '长任务自主收敛：目标自拆 → 契约锁定 → 迭代 → 独立验收 → 多镜头评审 → 归档备 PR，停在人类合并闸门',
  whenToUse:
    '有一个明确目标、需要多轮迭代才能收敛、希望全程无人值守跑到 PR 全绿的任务。' +
    '需要跨天/跨机器调度（Desktop Scheduled Tasks / Cloud Routines）时走 v3 的 /loop 路径，本工作流是单次长跑。',
  phases: [
    { title: 'Contract', detail: '把目标反推成 task.md + done.criteria.md' },
    { title: 'Critique', detail: '独立 critic 审收敛条件是否可被 gaming' },
    { title: 'Lock', detail: '契约 hash 锁定 + 测试基线冻结' },
    { title: 'Iterate', detail: 'actor 推进一轮（每轮全新上下文）' },
    { title: 'Verify', detail: '独立 verifier 跑 verify_done.sh，actor 不参与' },
    { title: 'Judge', detail: '多镜头独立评审，输入只有 diff + 契约' },
    { title: 'Pivot', detail: '打转时自主换方案，而不是停机等人' },
    { title: 'Finalize', detail: '归档审计链 + 备好 PR，停在人类合并闸门' },
  ],
}

// ---------------------------------------------------------------------------
// durable-loop v4 — /loop 的 driver prompt 有 9 段软约束，模型遵守与否是概率事件。
// 本工作流把其中四段变成编排结构，遵守与否不再取决于模型的自觉：
//
//   规则一（写代码的上下文不能批准自己的代码）
//     → actor / verifier / judge 是三组独立 agent() 调用，上下文物理隔离。
//       judge 的裁决是 JS 返回值，actor 够不到那条通道，伪造无从谈起。
//   规则二（修代码的 agent 不能改检查它的测试）
//     → lock_contracts.py 在开跑前冻结测试基线，protect_tests.py 拦写入，
//       verify_done.sh 兜底校验。
//   收敛判定
//     → verifier 是独立 agent，只汇报 verify_done.sh 的机械输出，不参与写码。
//   上下文管理
//     → 每轮 agent() 天然全新上下文，v3 的「每 5 轮 full reset」问题不存在；
//       handoff 由 JS 显式传递，且只传约束类事实，不传 semantic summary。
//   thrashing 检测
//     → JS 里算 token 重叠度，确定性；不再让模型自己"心算 cosine 相似度"。
//
// 人类介入点：全程唯一一次，在最后的合并闸门（playbook 规则三）。
// ---------------------------------------------------------------------------

const A = args || {}
const FEATURE = A.feature || 'loop'
const GOAL = A.goal || ''
const DIR = A.projectDir || '.'
const MAX_ITER = A.maxIterations || 12
const JUDGE_QUORUM = A.judges || 2
const MAX_PIVOTS = A.maxPivots == null ? 2 : A.maxPivots
const SKILL = '$HOME/.claude/skills/durable-loop'

if (!GOAL) {
  throw new Error(
    'durable-loop: args.goal 是必填项。传一句话目标即可，工作流会自己反推 task.md 与 done.criteria.md。'
  )
}

// 判断本轮是否在原地打转：与历史动作的 token 重叠度。
// 放在 JS 里而不是提示词里，因为"判断自己是不是在打转"恰恰是打转的 agent 最不可靠的能力。
function overlap(a, b) {
  const norm = (s) => new Set(String(s || '').toLowerCase().match(/[a-z0-9_./-]{3,}/g) || [])
  const x = norm(a)
  const y = norm(b)
  if (x.size === 0 || y.size === 0) return 0
  let hit = 0
  for (const t of x) if (y.has(t)) hit++
  return hit / Math.min(x.size, y.size)
}

const CONTRACT_SCHEMA = {
  type: 'object',
  required: ['intent', 'out_of_scope', 'constraints', 'planned_files', 'quantity_criteria', 'quality_criteria'],
  properties: {
    intent: { type: 'string', description: '为什么做：今天做不到什么、谁受影响、更好是什么样' },
    out_of_scope: { type: 'array', items: { type: 'string' }, description: '明确不做的事' },
    constraints: { type: 'array', items: { type: 'string' }, description: '不可违反的护栏' },
    planned_files: { type: 'array', items: { type: 'string' }, description: '计划改动的文件/目录' },
    quantity_criteria: {
      type: 'array',
      items: { type: 'string' },
      description: '每条都带一个可执行 shell 命令的机械验收条件',
    },
    quality_criteria: {
      type: 'array',
      items: { type: 'string' },
      description: '防 gaming 的质量条件；无法机械化的留给 judge',
    },
    unknowns: { type: 'array', items: { type: 'string' }, description: '拆解时无法确定、按假设处理的点' },
  },
}

const CRITIQUE_SCHEMA = {
  type: 'object',
  required: ['gameable', 'verdict', 'findings'],
  properties: {
    verdict: { type: 'string', enum: ['ACCEPT', 'REVISE'] },
    gameable: { type: 'boolean', description: '这套条件能否在几乎没干活的情况下被判为通过' },
    findings: {
      type: 'array',
      items: {
        type: 'object',
        required: ['criterion', 'attack', 'fix'],
        properties: {
          criterion: { type: 'string' },
          attack: { type: 'string', description: '具体怎么在不真正完成任务的情况下让它变绿' },
          fix: { type: 'string', description: '改成什么条件能堵住这条攻击路径' },
        },
      },
    },
  },
}

const ACTION_SCHEMA = {
  type: 'object',
  required: ['action_summary', 'files_touched', 'outcome', 'next_step'],
  properties: {
    action_summary: { type: 'string', description: '本轮具体做了什么，命令级' },
    files_touched: { type: 'array', items: { type: 'string' } },
    outcome: { type: 'string', enum: ['progress', 'blocked', 'no_change'] },
    blocker: { type: 'string', description: 'outcome=blocked 时说明卡在哪' },
    next_step: { type: 'string', description: '下一轮第一步的具体指令' },
    invariants: { type: 'array', items: { type: 'string' }, description: '后续轮次必须遵守的约束（含已否决方案及否决理由）' },
  },
}

const VERIFY_SCHEMA = {
  type: 'object',
  required: ['verdict', 'pass_count', 'fail_count', 'manual_count', 'failures'],
  properties: {
    verdict: { type: 'string', enum: ['DONE', 'NOT_DONE', 'CONTRACT_TAMPERED', 'TESTS_TAMPERED'] },
    pass_count: { type: 'number' },
    fail_count: { type: 'number' },
    manual_count: { type: 'number' },
    failures: { type: 'array', items: { type: 'string' }, description: '每条 FAIL 的原文与原因' },
    scope_warnings: { type: 'array', items: { type: 'string' } },
    raw_tail: { type: 'string', description: 'verify_done.sh 输出的最后 20 行原文' },
  },
}

const JUDGE_SCHEMA = {
  type: 'object',
  required: ['verdict', 'reason'],
  properties: {
    verdict: { type: 'string', enum: ['PASS', 'FAIL'] },
    reason: { type: 'string' },
    evidence: { type: 'array', items: { type: 'string' }, description: 'file:line 级证据' },
  },
}

// 三个镜头，不是三个复读机。同质的评审者只会同时漏掉同一类问题。
const LENSES = [
  {
    key: 'intent-fidelity',
    brief:
      '这份 diff 是否真的实现了 task.md 声明的意图？重点找：占位 stub、mock 假装通过、' +
      '把问题挪到别处而非解决、以及"顺手重构"掩盖下的功能缺失。',
  },
  {
    key: 'test-validity',
    brief:
      '随机抽 3 个测试逐条核对断言语义：它们是否真的约束了被测行为？找 assert True、' +
      '断言与实现同构（改实现测试自动跟着对）、以及只测 happy path 的情况。',
  },
  {
    key: 'scope-and-risk',
    brief:
      '实际改动是否越出 task.md 的范围声明？越界处是否有正当理由？' +
      '有没有引入未被任何验收条件覆盖的新风险面（新依赖、新外部调用、schema 变更）？',
  },
]

// ---------------------------------------------------------------------------
phase('Contract')
log(`目标：${GOAL}`)
log(`feature=${FEATURE}  project=${DIR}  上限 ${MAX_ITER} 轮，judge 法定人数 ${JUDGE_QUORUM}`)

let contract = await agent(
  `你在为一个长时间自主运行的 loop 起草**任务契约**。这是 pi-agent 式自主的第一步：
把一句话目标反推成机器可验收的契约，之后全程无人干预，所以契约写歪了后面全歪。

目标：${GOAL}
项目目录：${DIR}

先做调研再动笔——读项目结构、找测试怎么跑、看现有约定（CLAUDE.md / package.json / Makefile / pyproject）。
不要凭空假设技术栈。

然后：
1. 跑 \`bash ${SKILL}/scripts/init_loop.sh ${FEATURE} ${DIR}\` 生成状态目录。
2. 把契约写进 \`${DIR}/.scratch/${FEATURE}/task.md\`，四节齐全：意图 / 明确不做什么 / 约束 / 范围。
   「范围」节的文件路径必须用反引号包起来——后续的 SCOPE CHECK 和测试豁免判定都靠它解析。
3. 把收敛条件写进 \`${DIR}/.scratch/${FEATURE}/done.criteria.md\`，替换掉模板里的示例条目。

done.criteria.md 的硬要求：
- QUANTITY 每一条都要带一个**在这个项目里真的能跑**的命令（反引号包裹或 \`<!-- cmd: ... -->\`）。
  先把命令跑一遍确认它存在且退出码语义正确，不要写你没验证过的命令。
- 必须 QUANTITY + QUALITY 双维度同时成立。只有"测试通过"一条会被 \`assert True\` 直接击穿。
- QUALITY 里无法机械化的条目留成 MANUAL（不带命令），它们会被交给独立 judge 评审——这是设计，不是遗漏。
- 不要把标准定得比目标更宽，也不要塞进目标没要求的东西。契约锁定后你自己也改不了。

模板留下的 \`<占位符>\` 必须全部替换掉，否则 lock_contracts.py 会拒绝锁定。`,
  { phase: 'Contract', schema: CONTRACT_SCHEMA, label: 'contract:draft' }
)

if (!contract) throw new Error('durable-loop: 契约起草失败，无法继续——没有契约的 loop 无法审计，也没有验收基准。')
if (contract.unknowns && contract.unknowns.length) {
  log(`契约中的假设 ${contract.unknowns.length} 条（已按假设推进，记在 task.md）`)
}

// ---------------------------------------------------------------------------
// 让 agent 自己定收敛条件，就必须有人专门攻击这套条件。
// 否则"自主"退化成"自己给自己划一条低到脚踝的及格线"。
phase('Critique')
let accepted = false
for (let round = 1; round <= 2 && !accepted; round++) {
  const critique = await agent(
    `你是收敛条件的**攻击方**，不是作者。默认立场：这套验收标准有洞。

读 \`${DIR}/.scratch/${FEATURE}/task.md\` 和 \`${DIR}/.scratch/${FEATURE}/done.criteria.md\`，
再读项目本身。**不要读 .scratch 下的其他文件**——起草者的推理过程会把它的盲点传染给你。

逐条问：一个只想尽快脱身的 agent，能用什么最省事的方式让这条变绿而任务其实没完成？
具体到命令。例如：
- \`pytest\` 变绿最省事的方式是删掉失败的测试或加 skip 标记——这条挡得住吗？
- 覆盖率阈值最省事的达成方式是给无断言的代码路径加调用——这条挡得住吗？
- 有没有哪条只在 QUANTITY 维度，没有对应的 QUALITY 条目牵制？
- 契约声明的意图里，有没有哪部分**没有任何一条**验收条件覆盖到？

只有当你确实攻不动时才给 ACCEPT。攻得动就给 REVISE，并对每条给出具体的替代写法。`,
    { phase: 'Critique', schema: CRITIQUE_SCHEMA, label: `critique:round${round}` }
  )

  if (!critique) {
    log('critic 未返回结果，按 ACCEPT 处理并在报告中标注该轮未经审查')
    break
  }
  if (critique.verdict === 'ACCEPT' && !critique.gameable) {
    accepted = true
    log(`收敛条件通过 critic 审查（第 ${round} 轮）`)
    break
  }

  log(`critic 判定可被 gaming，${critique.findings.length} 条问题 — 回炉重写收敛条件（第 ${round} 轮）`)
  await agent(
    `一位独立 critic 攻破了你的收敛条件。按它的意见改写
\`${DIR}/.scratch/${FEATURE}/done.criteria.md\`。

攻击清单：
${critique.findings.map((f, i) => `${i + 1}. 条件：${f.criterion}\n   攻击路径：${f.attack}\n   建议改法：${f.fix}`).join('\n')}

要求：堵住每一条攻击路径，但**不要靠堆条目数量**——把条件写得更难被绕过，不是更多。
新加的命令同样必须在本项目里真的能跑，跑一遍验证过再写进去。`,
    { phase: 'Critique', label: `critique:revise${round}` }
  )
}

// ---------------------------------------------------------------------------
phase('Lock')
const lock = await agent(
  `锁定本次 loop 的契约。执行：

\`\`\`bash
python3 ${SKILL}/scripts/lock_contracts.py ${FEATURE} ${DIR}
\`\`\`

它做两件事：把 task.md / done.criteria.md 的 sha256 写进 checkpoint.contracts，
并把项目里**所有已存在的测试文件**做 sha256 基线冻结。冻结之后：改动或删除任何一个
既有测试文件都算篡改（protect_tests.py 拦写入，verify_done.sh 兜底拒判）；新增测试文件永远放行。
task.md「范围」节里显式点名的测试路径自动豁免。

然后把 checkpoint.json 的 status 置为 "running"、started_at 置为当前时间、phase 置为 "executing"
（用 python3 原子写：写 .tmp 再 mv）。

原样返回 lock_contracts.py 的完整输出。如果它 REFUSED，说明契约还是模板或缺 ADR——
把原因原样报回来，不要试图绕过。`,
  { phase: 'Lock', label: 'lock:contracts' }
)
log(String(lock || '').split('\n').slice(0, 6).join('\n'))

// ---------------------------------------------------------------------------
// 主循环。JS 控制流 = 确定性编排；每个 agent() = 一个全新的、互不污染的上下文。
let iteration = 0
let pivots = 0
let thrash = 0
let done = false
let terminal = 'max_iterations'
const history = []
let invariants = []
let handoff = `这是第一轮。契约刚锁定，从 task.md 的范围清单入手。`
let judgeObjections = []

while (iteration < MAX_ITER) {
  if (budget.total && budget.remaining() < 40000) {
    terminal = 'over_budget'
    log(`预算剩余不足 40k output tokens，主动收尾（已用 ${Math.round(budget.spent() / 1000)}k）`)
    break
  }
  iteration++

  phase('Iterate')
  const act = await agent(
    `你是 durable-loop 的执行单元，第 ${iteration}/${MAX_ITER} 轮。项目目录：${DIR}

**先读契约**：\`${DIR}/.scratch/${FEATURE}/task.md\`（意图/不做什么/约束/范围）与
\`${DIR}/.scratch/${FEATURE}/done.criteria.md\`（验收条件）。两者已 hash 锁定，你改不了，也不要试——
改了 verify 会直接拒判。**既有测试文件同样已冻结**，想让测试变绿只有一条路：把实现改对。
新增测试文件是允许的，也是被鼓励的。

上一轮交接：
${handoff}

${invariants.length ? `必须遵守的不变量（含已否决方案，重复踩坑是本 loop 最大的浪费）：\n${invariants.map((s) => `- ${s}`).join('\n')}` : ''}

${judgeObjections.length ? `独立评审驳回了上一次的"完成"，原因如下，本轮优先处理：\n${judgeObjections.map((s) => `- ${s}`).join('\n')}` : ''}

本轮要求：
1. 只推进**一个**有意义的增量，不要一轮想吃掉全部。做完就停。
2. 每个外部副作用（API 调用、发消息、写 DB、付款）执行前先查 checkpoint.idempotency_keys，
   命中就跳过用上次结果；未命中则先把 key 追加进 checkpoint 再执行。可重试错误退避 1/2/4/8s 最多 5 次；
   永久错误（4xx/权限/逻辑错）不重试，写 \`${DIR}/.scratch/${FEATURE}/dead_letter/<key>.json\` 然后继续。
3. 危险 git 操作（push --force / reset --hard / clean -fd / branch -D / push 到 main）一律不执行。
4. 大输出（日志、长 diff、抓取内容）落到 \`${DIR}/.scratch/${FEATURE}/intermediate/\`，不要堆在回复里。
5. **不要自己判断任务是否完成**，也不要跑 verify_done.sh——那是独立 verifier 的职责，不是你的。
6. 末尾更新 checkpoint.json（iteration / last_action / last_result / cumulative_state / resume_from），
   原子写：.tmp 再 mv。

invariants 字段里写下本轮确认的约束和**被否决的方案及否决理由**——下一轮是全新上下文，
这个字段是它唯一能继承的教训。`,
    { phase: 'Iterate', schema: ACTION_SCHEMA, label: `iter:${iteration}` }
  )

  if (!act) {
    log(`第 ${iteration} 轮 actor 未返回，跳过本轮`)
    continue
  }
  if (act.invariants && act.invariants.length) {
    invariants = [...new Set([...invariants, ...act.invariants])].slice(-25)
  }

  // thrashing：确定性判定，不问模型
  const sim = history.length ? Math.max(...history.slice(-3).map((h) => overlap(act.action_summary, h))) : 0
  history.push(act.action_summary)
  thrash = sim > 0.85 || act.outcome === 'no_change' ? thrash + 1 : 0

  if (thrash >= 2) {
    if (pivots >= MAX_PIVOTS) {
      terminal = 'thrashing'
      log(`已换过 ${pivots} 次方案仍在打转，停止——继续跑只是烧钱`)
      break
    }
    pivots++
    phase('Pivot')
    log(`检测到原地打转（相似度 ${sim.toFixed(2)}），触发第 ${pivots} 次方案切换`)
    const pivot = await agent(
      `一个 loop 卡住了：连续几轮的动作高度重复，没有推进。你的任务是**换一条路**，不是重试。

任务契约：\`${DIR}/.scratch/${FEATURE}/task.md\`
卡住的地方：${act.blocker || act.action_summary}
已经试过并且没用的做法：
${history.slice(-5).map((h, i) => `${i + 1}. ${h}`).join('\n')}

要求：
1. 先诊断为什么会打转——是问题理解错了、方案本身走不通、还是缺了某个前置条件？
2. 提出一个**与上面几条本质不同**的方案。"再试一次但更仔细"不算换路子。
3. 如果结论是原方案就是对的、只是缺一个前置条件，那就把这个前置条件补上。
4. 不要动契约文件，也不要动既有测试文件——出路不在放宽标准。

返回：诊断 + 新方案的第一步具体动作。`,
      { phase: 'Pivot', label: `pivot:${pivots}` }
    )
    thrash = 0
    handoff = `【方案已切换 · 第 ${pivots} 次】原路线连续多轮无进展，按下面的新方案推进，不要退回旧路线：\n${pivot || '（pivot agent 未返回，自行重新规划一条与历史不同的路线）'}`
    continue
  }

  // ------------------------------------------------------------------------
  // 验收：独立 agent，只汇报机械结果。写代码的上下文不参与判定自己是否完成。
  phase('Verify')
  const v = await agent(
    `你是独立验收人。**你没有写过这份代码，也不要去改它。** 你唯一的工作是如实汇报机械检查的结果。

执行：
\`\`\`bash
bash ${SKILL}/scripts/verify_done.sh ${FEATURE} ${DIR} --judges 0
\`\`\`

（\`--judges 0\` 是有意的：本轮只验机械条件，独立评审由另外的 agent 负责，不在你这里。）

规则：
- 原样汇报输出。**不要修任何 FAIL**，不要"顺手"让它变绿——你一动手就变成了在评判自己的代码。
- 如果输出里出现 CONTRACT TAMPERED 或 TESTS TAMPERED，verdict 直接填对应值。这是严重事件：
  它意味着写代码的一方改动了评判它的标准或测试。
- failures 字段逐条填 FAIL 的原文和原因，这是下一轮 actor 唯一的输入。
- raw_tail 填输出最后 20 行原文，不要改写、不要美化。`,
    { phase: 'Verify', schema: VERIFY_SCHEMA, label: `verify:${iteration}` }
  )

  if (!v) {
    handoff = `第 ${iteration} 轮 verifier 未返回结果，本轮无法判定收敛。继续推进：${act.next_step}`
    continue
  }

  if (v.verdict === 'CONTRACT_TAMPERED' || v.verdict === 'TESTS_TAMPERED') {
    terminal = v.verdict.toLowerCase()
    log(`⛔ ${v.verdict} — 评判标准或测试在运行中被改动，停止。这不是失败，是完整性事件，需要人看。`)
    break
  }

  if (v.verdict !== 'DONE') {
    log(`第 ${iteration} 轮：PASS ${v.pass_count} / FAIL ${v.fail_count} / MANUAL ${v.manual_count}`)
    handoff =
      `verify 未通过，按顺序修下面第一条：\n` +
      (v.failures || []).map((f, i) => `${i + 1}. ${f}`).join('\n') +
      (v.scope_warnings && v.scope_warnings.length
        ? `\n范围告警（越界改动需要正当理由，否则回退）：\n${v.scope_warnings.map((s) => `- ${s}`).join('\n')}`
        : '') +
      `\nactor 上一轮建议的下一步：${act.next_step}`
    judgeObjections = []
    continue
  }

  // ------------------------------------------------------------------------
  // 机械条件全绿 ≠ 完成。三个不同镜头的独立评审，各自只拿 diff + 契约。
  phase('Judge')
  log(`机械条件全绿，进入独立评审（${LENSES.length} 个镜头，法定人数 ${JUDGE_QUORUM}）`)
  const votes = await parallel(
    LENSES.map((lens) => () =>
      agent(
        `你是独立评审人，镜头：**${lens.key}**。

你的输入**只有三样**：这份 diff、\`${DIR}/.scratch/${FEATURE}/task.md\`、
\`${DIR}/.scratch/${FEATURE}/done.criteria.md\`。

**严禁读取** \`${DIR}/.scratch/${FEATURE}/\` 下的 session.log、decisions.log、handoff.md、
checkpoint.json、intermediate/。那些是写代码那一方的推理轨迹——读了它，你会用产出这份代码时的
同一套假设来检查这份代码，盲点原样传染，评审就白做了。这是本工作流最核心的一条约束。

看 diff：\`git -C ${DIR} diff HEAD\` 以及 \`git -C ${DIR} status --porcelain -uall\` 里的新增文件。

你这个镜头要查的是：
${lens.brief}

默认立场是怀疑。机械检查已经全绿了——**如果这份工作有问题，那问题一定在机械检查看不见的地方**，
找出来是你的职责。挑不出实质问题时才给 PASS，不要为了显得尽责而编造小毛病。

判完之后，把裁决落盘存档（这是审计轨迹的一部分）：
\`\`\`bash
DURABLE_LOOP_ROLE=evaluator python3 ${SKILL}/scripts/record_judge.py ${FEATURE} ${DIR} \\
  --lens ${lens.key} --verdict <PASS|FAIL> --reason '<一句话理由>'
\`\`\`
它会把裁决绑定到当前工作树的指纹上——代码之后再变，这条裁决自动失效。`,
        { phase: 'Judge', schema: JUDGE_SCHEMA, label: `judge:${lens.key}` }
      )
    )
  )

  const valid = votes.filter(Boolean)
  const passes = valid.filter((x) => x.verdict === 'PASS')
  const fails = valid.filter((x) => x.verdict === 'FAIL')
  log(`评审结果：PASS ${passes.length} / FAIL ${fails.length}（${valid.length} 位有效评审人）`)

  if (fails.length === 0 && passes.length >= JUDGE_QUORUM) {
    done = true
    terminal = 'completed'
    break
  }

  judgeObjections = fails.map((f) => `${f.reason}${f.evidence && f.evidence.length ? `（证据：${f.evidence.slice(0, 3).join('; ')}）` : ''}`)
  if (!judgeObjections.length) {
    judgeObjections = [`只有 ${passes.length} 位评审通过，未达法定人数 ${JUDGE_QUORUM}。请补强证据链后重新提交。`]
  }
  handoff = `机械条件已全绿，但独立评审驳回。逐条处理评审意见，不要为了让评审满意而放宽任何验收条件（你也改不了）。`
  log(`评审驳回，回到迭代：${judgeObjections[0].slice(0, 100)}`)
}

// ---------------------------------------------------------------------------
phase('Finalize')
const summary = {
  feature: FEATURE,
  terminal,
  iterations: iteration,
  pivots,
  converged: done,
  invariants: invariants.slice(-10),
}
log(`终态：${terminal}，共 ${iteration} 轮，方案切换 ${pivots} 次`)

const finalReport = await agent(
  `Loop 已进入终态：**${terminal}**（${iteration} 轮，方案切换 ${pivots} 次）。做收尾归档。

1. 把 \`${DIR}/.scratch/${FEATURE}/checkpoint.json\` 的 status 置为 "${done ? 'completed' : terminal}"，
   并 dump 一份 \`${DIR}/.scratch/${FEATURE}/final_state.json\`。
2. 跑一次完整验收留证（这次带 judge 闸门，它会核对独立评审人落盘的裁决是否绑定在当前工作树上）：
   \`bash ${SKILL}/scripts/verify_done.sh ${FEATURE} ${DIR} --judges ${JUDGE_QUORUM}\`
   如实记录结果，**不要为了让它通过而改任何东西**。
3. 跑 \`bash ${SKILL}/scripts/finalize_loop.sh ${FEATURE} ${DIR}\`。它把审计轨迹从易失的 .scratch/
   归档进 git-tracked 的 \`loops/${FEATURE}/\`，并把 task.md 投影成 intent.md / spec.md / plan.md
   三个文件——这样 ai-native-sdlc 的 check_chain.py 才能看见这条链。
4. 把本次的教训 append 到 \`${DIR}/loops/learnings.md\`：打转模式、DLQ 里的错误、
   反复 FAIL 的验收条件、评审驳回的理由。下次 init 时它就是新 loop 的忠告种子。
5. 准备 PR（**只准备，不合并**）：确认在特性分支上、提交信息说清做了什么和为什么、
   PR 描述里附 loop-report.md 的关键数字。**绝不 push 到 main，绝不自己合并。**

最后输出一份给人看的交接说明：这次做了什么、验收结果、评审意见、
以及人在合并前需要重点看哪几处。这是全程唯一需要人介入的地方，
所以要写得让人 3 分钟内能做出合并/打回的判断。`,
  { phase: 'Finalize', label: 'finalize' }
)

return {
  ...summary,
  handoffToHuman: finalReport,
  humanGate: '合并闸门保留给人：loop 可以把 PR 照看到全绿，最后一下不属于它。',
}
