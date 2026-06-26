# CI 集成说明

CI 中的核心顺序固定为：

1. 安装 Luna。
2. `luna ruleset sync` 同步 git-backed rulesets。
3. `luna prepare` 生成 `.code-review` 预分析包。
4. `luna review` 调用模型生成 Markdown 报告。
5. 可选：`luna publish-gitlab` 回写 GitLab MR note。

## GitLab CI

样例文件：

- `ci/gitlab/luna.gitlab-ci.yml`

需要配置的 CI 变量：

- `GITLAB_TOKEN`：有 MR note 写权限的 token。
- `LUNA_API_KEY`：模型 provider API key。
- `LUNA_MODEL`：模型名。

规则源接入：

- 项目仓库提交 `.luna.yaml` 和 `.luna.rulesets.yaml`。
- 如果 ruleset 使用 `source: git`，CI 先运行：

```bash
luna ruleset sync --repo-path . --cache-dir "$LUNA_RULESET_CACHE_DIR"
```

然后 `prepare` 通过 `--ruleset-cache-dir` 使用同一个 cache 目录。

## GitHub Actions

样例文件：

- `ci/github/luna.yml`

当前 GitHub 样例先输出 `.code-review` artifact，不做 PR 评论回写。后续可新增 `publish-github` 命令，用 GitHub REST API 写 PR comment。

需要配置：

- repository secret：`LUNA_API_KEY`
- repository variable：`LUNA_MODEL`
