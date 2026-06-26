# ast-grep Demo

这个 demo 用来快速验证 Luna 的 ast-grep 规则召回链路。

它会构造一个临时 git repo：

- 第一次提交使用 `before/sample.cpp`
- 同时写入 `.luna.yaml` 和 `.luna.rulesets.yaml`，通过 ruleset registry 启用 demo 规则源
- 第二次提交使用 `after/sample.cpp`
- 然后调用 `scripts/review_commit.py` 审查第二次提交

预期命中两类规则：

- `cpp.move_semantics.std_move_review`
- `business.gray_release.backward_compatibility`

运行：

```bash
bash examples/ast-grep-demo/run_demo.sh
```

默认 Linux 使用 Docker runner，非 Linux 使用本机 local runner：

```bash
AST_GREP_RUNNER=docker bash examples/ast-grep-demo/run_demo.sh
```

如需验证宿主机本地 ast-grep，可显式设置：

```bash
AST_GREP_RUNNER=local bash examples/ast-grep-demo/run_demo.sh
```

成功时脚本会打印：

- 临时 repo 路径
- 被 review 的 commit
- 输出 JSON / Markdown 路径
- 规则召回统计
- 每个 review block 命中的 rule id
