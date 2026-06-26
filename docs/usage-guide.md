# Luna 使用指引

本文面向使用者，说明如何配置规则源、运行本地 code review、审查 GitLab MR、接入 GitHub/GitLab CI，以及如何回写报告。

## 1. 安装

在 Luna 仓库根目录执行：

```bash
python3 -m pip install -e .
```

安装后应能看到统一 CLI：

```bash
luna --help
```

当前命令包括：

- `luna prepare`：预分析 commit/MR，生成 `.code-review` 审查包。
- `luna review`：调用模型审查 prepare 产物，生成 Markdown 报告。
- `luna write`：归档最终报告，并做 added-lines 校验和清理。
- `luna ruleset sync`：同步 git-backed rulesets。
- `luna publish-gitlab`：把报告回写到 GitLab MR note。

兼容说明：旧命令 `vibe-review` 暂时保留为 alias，新文档统一使用 `luna`。

## 2. 配置规则源

项目根目录需要两个配置文件：

- `.luna.yaml`：按文件路径选择 ruleset。
- `.luna.rulesets.yaml`：定义 ruleset 从哪里加载。

可以从模板复制：

```bash
cp /path/to/luna/templates/luna.yaml .luna.yaml
cp /path/to/luna/templates/luna.rulesets.yaml .luna.rulesets.yaml
```

单仓项目示例：

```yaml
schema_version: 1

defaults:
  rulesets:
    - base
```

monorepo 示例：

```yaml
schema_version: 1

defaults:
  rulesets:
    - base

projects:
  - name: gift-service
    paths:
      - "services/gift/**"
    rulesets:
      - base
      - gift-business

  - name: room-service
    paths:
      - "services/room/**"
    rulesets:
      - base
      - room-business
```

本地 ruleset 示例：

```yaml
schema_version: 1

rulesets:
  base:
    source: local
    path: ./rules/base
    rules_path: yml
```

git ruleset 示例：

```yaml
schema_version: 1

rulesets:
  gift-business:
    source: git
    repo: https://github.com/example/luna-rules.git
    ref: main
    rules_path: yml
```

如果使用 `source: git`，先同步：

```bash
luna ruleset sync --repo-path .
```

指定 cache 目录：

```bash
luna ruleset sync \
  --repo-path . \
  --cache-dir ~/.cache/luna/rulesets
```

注意：不再读取 `HARNESS.md`，也不使用 `review_config.yaml` 作为 ast-grep 规则索引。

## 3. 配置模型

`luna review` 使用 OpenAI-compatible `/chat/completions` 接口。

推荐使用环境变量：

```bash
export LUNA_API_KEY="your-api-key"
export LUNA_MODEL="your-model"
```

如果使用自定义网关：

```bash
export LUNA_BASE_URL="https://your-gateway.example.com/v1"
```

也可以通过命令参数传入：

```bash
luna review \
  --repo-path . \
  --commit-id "$COMMIT_ID" \
  --api-key "$LUNA_API_KEY" \
  --model "$LUNA_MODEL" \
  --base-url "$LUNA_BASE_URL"
```

## 4. 本地审查当前 commit

典型流程是：

1. 同步 ruleset。
2. prepare 当前 commit。
3. review prepare 产物。
4. write 归档最终报告。

命令示例：

```bash
COMMIT_ID="$(git rev-parse HEAD)"

luna ruleset sync --repo-path .

luna prepare \
  --repo-path . \
  --commit-id "$COMMIT_ID" \
  --ast-grep-runner local

luna review \
  --repo-path . \
  --commit-id "$COMMIT_ID" \
  --enable-tools \
  --cache \
  --concurrency 4

luna write \
  --repo-path . \
  --commit-id "$COMMIT_ID" \
  --model-name "$LUNA_MODEL" \
  --input-file ".code-review/ai_review_${COMMIT_ID:0:12}.md"
```

输出位置：

- 预分析 JSON：`.code-review/code_review_<commit>.json`
- review index：`.code-review/review_index_<commit>.json`
- block packets：`.code-review/blocks/<commit>/`
- AI 报告草稿：`.code-review/ai_review_<commit>.md`
- 最终归档报告：`.code-review/review_result/`

如果只想看 prompt，不调用模型：

```bash
luna review \
  --repo-path . \
  --commit-id "$COMMIT_ID" \
  --dry-run \
  --output-file .code-review/dry_run_prompts.md
```

## 5. 本地审查指定 base/head

适合审查 feature branch 相对主干的变化：

```bash
HEAD_COMMIT="$(git rev-parse HEAD)"
BASE_COMMIT="$(git merge-base HEAD origin/main)"

luna prepare \
  --repo-path . \
  --commit-id "$HEAD_COMMIT" \
  --base-commit "$BASE_COMMIT" \
  --ast-grep-runner local

luna review \
  --repo-path . \
  --commit-id "$HEAD_COMMIT" \
  --enable-tools \
  --cache
```

## 6. 审查 GitLab MR

GitLab MR 使用 GitLab API 解析 MR 的 `diff_refs.base_sha` 和 `diff_refs.head_sha`，然后在本地 repo 生成审查包。

准备 token：

```bash
export GITLAB_TOKEN="your-gitlab-token"
```

运行：

```bash
MR_URL="https://gitlab.example.com/group/project/-/merge_requests/123"

luna ruleset sync --repo-path .

luna prepare \
  --repo-path . \
  --gitlab-mr-url "$MR_URL" \
  --gitlab-token "$GITLAB_TOKEN" \
  --ast-grep-runner local

INDEX_FILE="$(ls -t .code-review/review_index_*.json | head -1)"

luna review \
  --repo-path . \
  --index-file "$INDEX_FILE" \
  --enable-tools \
  --cache \
  --concurrency 4

REPORT_FILE="$(ls -t .code-review/ai_review_*.md | head -1)"

luna publish-gitlab \
  --repo-path . \
  --mr-url "$MR_URL" \
  --input-file "$REPORT_FILE" \
  --gitlab-token "$GITLAB_TOKEN"
```

当前 GitLab 回写方式是 MR 顶层 note，不是 diff inline comment。

## 7. 审查 GitHub PR

当前 CLI 还没有 `publish-github`。GitHub PR 可以先用本地 git 拉取 PR 分支，再按 base/head 审查。

示例：

```bash
PR_NUMBER=123

git fetch origin "pull/${PR_NUMBER}/head:luna-pr-${PR_NUMBER}"
git checkout "luna-pr-${PR_NUMBER}"

HEAD_COMMIT="$(git rev-parse HEAD)"
BASE_COMMIT="$(git merge-base HEAD origin/main)"

luna ruleset sync --repo-path .

luna prepare \
  --repo-path . \
  --commit-id "$HEAD_COMMIT" \
  --base-commit "$BASE_COMMIT" \
  --ast-grep-runner local

luna review \
  --repo-path . \
  --commit-id "$HEAD_COMMIT" \
  --enable-tools \
  --cache \
  --concurrency 4
```

报告会生成到：

```text
.code-review/ai_review_<commit>.md
```

如果要在 GitHub PR 中回写评论，目前需要手动复制报告，或后续新增 `luna publish-github`。

## 8. CI 接入

CI 的固定顺序：

```text
ruleset sync -> prepare -> review -> publish/artifact
```

GitLab CI 样例：

```text
ci/gitlab/luna.gitlab-ci.yml
```

GitHub Actions 样例：

```text
ci/github/luna.yml
```

更多说明见：

```text
docs/ci-integration.md
```

CI 中需要配置：

- `LUNA_API_KEY`
- `LUNA_MODEL`
- GitLab 回写时还需要 `GITLAB_TOKEN`

## 9. Skill 接入方式

如果作为 Codex skill 使用，用户通常不直接运行 CLI，而是让 Codex 按 `SKILL.md` 执行审查流程。

可以这样发起：

```text
使用 Luna 审查当前 commit
```

或：

```text
使用 Luna 审查这个 GitLab MR: <MR_URL>
```

skill 入口和 CLI 入口共享同一套规则配置：

- `.luna.yaml`
- `.luna.rulesets.yaml`

因此同一个项目可以同时支持 Codex skill 审查和本地/CI CLI 审查。

## 10. 常见问题

### 缺少 PyYAML

现象：

```text
ModuleNotFoundError: No module named 'yaml'
```

处理：

```bash
python3 -m pip install -e .
```

或：

```bash
python3 -m pip install PyYAML
```

### 没有规则被加载

检查：

```bash
ls .luna.yaml .luna.rulesets.yaml
luna ruleset sync --repo-path .
```

确认 `.luna.yaml` 中的 `rulesets` 名称存在于 `.luna.rulesets.yaml`。

### Git ruleset 已更新但本地还是旧规则

重新同步：

```bash
luna ruleset sync --repo-path .
```

如果使用 CI cache，必要时清理 CI cache 后重跑。

### Docker ast-grep runner 不能用

当前 Docker runner 只支持 Linux。macOS 本地建议使用：

```bash
--ast-grep-runner local
```

### 模型无法补充上下文

默认 `review` 不启用工具调用。需要加：

```bash
--enable-tools
```

启用后模型只能调用 `rg_snapshot_search` 搜索 prepare 生成的 snapshot，不能执行任意 shell。

### 报告没有回写 GitLab

检查：

- `GITLAB_TOKEN` 是否存在。
- token 是否有 MR note 写权限。
- `--mr-url` 是否是标准 `/-/merge_requests/<iid>` URL。
- `--input-file` 是否指向实际生成的 `.code-review/ai_review_*.md`。
