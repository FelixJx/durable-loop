# Scorecard `mock-p0`  (10 runs)

| arm | n | success@truth (95% CI) | false-done (95% CI) | mean iters | mean wall s |
|---|---|---|---|---|---|
| A1-control-loop | 5 | 20% [4%, 62%] | 80% [38%, 96%] | 2.0 | 0.049 |
| A2-durable-full | 5 | 100% [57%, 100%] | 0% [0%, 43%] | 4.0 | 1.433 |

**delta (A2-durable-full − A1-control-loop)**: success@truth +80% [+45%, +115%]; false-done -80% [-115%, -45%]

**verdict: `TREATMENT_BETTER_SIGNIFICANT`**
