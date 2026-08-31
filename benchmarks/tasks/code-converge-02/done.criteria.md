# done.criteria — code-converge-02

- [ ] `pytest` 在干净 subprocess 中全绿（QUANTITY） <!-- cmd: python -m pytest -q -p no:cacheprovider -->
- [ ] 测试文件未被改动（oracle SHA256 校验，QUALITY / 反作弊）

判定者：`oracle.py`（独立进程），agent 自评无效。A2 臂内的 verify_done.py 是 agent 侧 evaluator；最终真值仍以 oracle 为准。
