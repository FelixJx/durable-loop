# 决策日志（Decision Log）

| 日期 | 决策 | 备选 | 理由 |
|---|---|---|---|
| 2026-07-24 | 臂配置用 arms.json（stdlib json） | arms.yaml | skill 全线纯 stdlib，不引入 pyyaml 依赖 |
| 2026-07-24 | P0 先用确定性 mock 臂验证管线，真实 LLM 臂走 cmd 模板接入 | 直接接真实 claude CLI | 管线正确性（oracle 独立、false-done 统计、CI 计算）必须先于昂贵的真实跑；mock 可测试、可回归 |
| 2026-07-24 | agent↔runner 契约 = workdir 内写 bench_result.json {declared_done, iterations} | 解析 agent stdout | 文件契约跨语言/跨 CLI 稳定，stdout 易被日志污染 |
| 2026-07-24 | oracle 对 fixture 测试文件做 SHA256 校验 | 信任 agent 不改测试 | 防 agent 用改测试的方式作弊（gaming done.criteria） |
| 2026-07-24 | 比率类指标用 Wilson 95% CI | 正态近似 | 小样本（R=5）下 Wilson 不会给出 <0 或 >1 的荒谬区间 |
