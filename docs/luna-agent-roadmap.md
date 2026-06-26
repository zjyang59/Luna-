# Luna Code Review Agent 改造实施方案

本文档整理 `luna` 从当前 Codex skill / 本地预分析工具，演进为可通过 Skill、CLI、CI 和后续 Webhook 服务接入的 code review agent 的实施步骤。

核心原则：

- 不再读取 `HARNESS.md`，也不保留 `HARNESS.md` fallback。
- 规则选择只由结构化配置和 ruleset registry 决定。
- Skill 和 CLI 共享同一套 review core。
- GitHub/GitLab PR/MR 审查统一成 `ReviewSource`。
- CI 中先同步 ruleset，再执行 review。
- 报告必须记录 base/head sha、模型名、ruleset resolved commit，保证可复现。

## 目标架构

目标是把当前仓库拆成四层能力：

```text
luna
├── pre-analysis core
│   ├── materialize snapshot
│   ├── parse diff
│   ├── build review blocks
│   ├── resolve rule context
│   ├── run ast-grep
│   └── write review index / block packets
├── agent runtime
│   ├── load review groups
│   ├── call model by API key
│   ├── run rg snapshot search tool
│   ├── produce structured findings
│   └── render markdown
├── adapters
│   ├── Codex skill
│   ├── local CLI
│   ├── GitLab MR
│   ├── GitHub PR
│   ├── GitLab/GitHub CI
│   └── future webhook service
└── publishers
    ├── local markdown
    ├── GitLab MR note
    └── GitHub PR comment
```

当前仓库已经具备较完整的 `pre-analysis core` 雏形，重点是把规则解析、CLI、agent runtime 和平台接入补齐。

## Step 1：整理现有 Codex Skill 接入

### 目标

先把当前 skill 形态整理干净，确保它仍然可以作为 Codex skill 稳定使用，同时不把未来 CLI agent 的复杂度塞进 `SKILL.md`。

### 要做什么

1. 补充 `agents/openai.yaml`。
2. 修正 `SKILL.md` 中关于规则来源的说明。
3. 移除或改写所有 `HARNESS.md` / `review_config.yaml` 作为规则索引的描述。
4. 保留当前预分析链路：生成 snapshot、review blocks、review index、block packets。
5. 不在 skill 文档中写大量产品规划和实现说明，避免污染 skill 上下文。

### 实现方式

新增：

```text
agents/openai.yaml
```

建议内容：

```yaml
display_name: Luna
short_description: 对 git commit、GitLab MR 或 GitHub PR 做基于 snapshot、AST、ast-grep 和 AI 取证的代码审查。
default_prompt: 审查指定 commit/MR/PR，读取 review_index 和 block packets，使用 snapshot 搜索补充证据，并输出锚定新增行的 findings。
```

更新 `SKILL.md`：

- 把规则加载入口改为 `.luna.yaml` + ruleset registry。
- 明确 `HARNESS.md` 不再读取。
- 保留 AI 审查协议：从 `review_index` 开始，按 `review_groups` 读取 block packets，使用 `rg` 对 snapshot 取证。
- 保留最终写入逻辑：调用 `write_review_result.py` 或未来 `luna write`。

### 验收标准

- `SKILL.md` 不再提 `HARNESS.md` 作为规则入口。
- `agents/openai.yaml` 存在，并与 skill 能力一致。
- 当前 skill 仍能指导 Codex 完成“预分析 -> AI 审查 -> 写报告”的流程。
- 没有把规划文档接入 skill runtime 加载路径。

## Step 2：用 `.luna.yaml` 替换规则索引逻辑

### 目标

用结构化配置统一支持 single project 和 monorepo 的规则选择。

新的规则解析链路：

```text
changed file
  -> 读取 repo 根目录 .luna.yaml
  -> 根据 projects[].paths 匹配项目
  -> 得到 rulesets
  -> 从 ruleset registry 解析规则源
  -> 生成 block allowed_rule_ids
  -> ast-grep scan
  -> 按 block 所属 rulesets 过滤 matched_rules
```

### 配置文件格式

单仓：

```yaml
schema_version: 1

defaults:
  rulesets:
    - cpp-base
    - business-gift
```

Monorepo：

```yaml
schema_version: 1

defaults:
  rulesets:
    - cpp-base

projects:
  - name: gift-service
    paths:
      - imserver/gift/**
    rulesets:
      - cpp-base
      - business-gift

  - name: room-service
    paths:
      - imserver/room/**
    rulesets:
      - cpp-base
      - business-room

  - name: java-pay-service
    paths:
      - pay-service/**
    rulesets:
      - java-base
      - business-pay
```

### 匹配规则

1. 如果文件路径命中某个 `projects[].paths`，使用该 project 的 rulesets。
2. 如果命中多个 project：
   - 第一版直接报错，要求配置消歧。
   - 后续可支持 `priority` 字段。
3. 如果没有命中 project：
   - 使用 `defaults.rulesets`。
4. 如果 defaults 也为空：
   - 不加载规则，并输出明确 warning。

### 要改的代码

新增：

```text
scripts/rule_context.py
```

核心数据结构：

```python
@dataclass
class ProjectRuleContext:
    context_id: str
    project_name: str
    config_path: str
    matched_path_patterns: list[str]
    rulesets: list[str]
    rule_source_dirs: list[Path]
    enabled_rule_ids: set[str]
    warnings: list[str]
```

核心接口：

```python
def load_project_review_config(repo_path: Path, config_path: str = "") -> ProjectReviewConfig:
    ...

def resolve_project_rule_context(
    repo_path: Path,
    file_path: str,
    config: ProjectReviewConfig,
    registry: RulesetRegistry,
) -> ProjectRuleContext:
    ...
```

替换：

```text
scripts/harness_rules.py
resolve_harness_rule_source()
discover_nearest_harness()
extract_vibe_rule_roots_from_harness()
```

在 `review_commit.py` 中替换当前规则解析逻辑：

```text
旧:
block -> resolve_harness_rule_source(repo_path, block.file_path)

新:
block -> resolve_project_rule_context(repo_path, block.file_path, config, registry)
```

### 输出字段调整

旧字段：

```json
{
  "harness_path": "...",
  "rule_source_dirs": [...]
}
```

新字段：

```json
{
  "rule_config_path": "/repo/.luna.yaml",
  "project_name": "gift-service",
  "matched_path_patterns": ["imserver/gift/**"],
  "rulesets": ["cpp-base", "business-gift"],
  "rule_source_dirs": [
    "~/.cache/luna/rulesets/cpp-base/yml",
    "~/.cache/luna/rulesets/business-gift/yml"
  ],
  "enabled_ast_grep_rule_count": 42
}
```

兼容期可以保留旧字段但置空或标记 deprecated；新逻辑不再读取 `HARNESS.md`。

### 验收标准

- 仓库中不存在从 `HARNESS.md` 解析规则的运行时逻辑。
- single project 只配置 defaults 即可运行。
- monorepo 可按路径匹配不同 rulesets。
- 输出中能明确看到每个 block 使用了哪个 project、哪些 rulesets、哪些 rule source dirs。
- 未命中配置时有明确 warning，而不是静默降级。

## Step 3：实现 ruleset registry、sync 和 update

### 目标

把“项目使用哪些规则”和“规则从哪里来”分离。

项目配置 `.luna.yaml` 只写 ruleset 名称；ruleset 的来源、版本、缓存路径由 registry 管。

### Registry 文件格式

建议仓库内提交：

```text
.luna.rulesets.yaml
```

示例：

```yaml
schema_version: 1

rulesets:
  cpp-base:
    source: git
    repo: https://github.com/your-org/vibe-rules-cpp-base.git
    ref: v1.2.0
    rules_path: yml

  business-gift:
    source: git
    repo: https://gitlab.example.com/review-rules/business-gift.git
    ref: main
    rules_path: yml

  local-experimental:
    source: local
    path: ~/dev/my-rules/yml
```

### Ruleset 来源类型

第一版建议支持：

```text
local
git
```

后续再支持：

```text
http archive
remote ruleset service
```

### CLI 命令

同步规则：

```bash
luna ruleset sync \
  --config .luna.yaml \
  --registry .luna.rulesets.yaml \
  --cache-dir ~/.cache/luna/rulesets
```

更新单个 ruleset：

```bash
luna ruleset update business-gift
```

更新全部 Git rulesets：

```bash
luna ruleset update --all
```

固定版本：

```bash
luna ruleset pin business-gift --ref v1.3.0
```

查看规则源：

```bash
luna ruleset list
```

校验规则：

```bash
luna ruleset doctor
```

### Git ruleset 更新逻辑

如果本地缓存不存在：

```text
git clone <repo> <cache-dir>/<ruleset-name>
git checkout <ref>
```

如果本地缓存存在：

```text
git fetch --tags
git checkout <ref>
如果 ref 是分支，执行 git pull --ff-only
如果 ref 是 tag/sha，只 checkout，不自动升级
```

如果本地有未提交修改：

```text
默认拒绝 update
用户显式 --force 才丢弃本地修改
```

### Lock 文件

为了保证 CI 可复现，建议支持：

```text
.luna.lock
```

示例：

```yaml
schema_version: 1

rulesets:
  cpp-base:
    source: git
    repo: https://github.com/your-org/vibe-rules-cpp-base.git
    ref: v1.2.0
    resolved_commit: 4b91a2c...

  business-gift:
    source: git
    repo: https://gitlab.example.com/review-rules/business-gift.git
    ref: main
    resolved_commit: 8f31a9c...
```

CI 可使用 lock：

```bash
luna ruleset sync \
  --registry .luna.rulesets.yaml \
  --lock .luna.lock
```

### 凭证处理

规则仓库如果是私有的，token 只从环境变量读取：

```text
LUNA_RULES_TOKEN
GITHUB_TOKEN
GITLAB_TOKEN
```

要求：

- 不把 token 写入 `.luna.rulesets.yaml`。
- 不把 token 写入 review 产物。
- 不在日志里打印带 token 的 clone URL。

### 验收标准

- CI 环境可以从空缓存同步 rulesets。
- 本地开发者可以通过 `luna ruleset update` 更新规则。
- 报告中记录每个 ruleset 的 source、ref、resolved commit。
- 私有规则仓库通过 CI secrets 可访问。
- lock 文件可固定规则版本。

## Step 4：把现有脚本包化为可安装 CLI

### 目标

把当前 `scripts/*.py` 从“脚本集合”整理成可安装 Python 包，提供统一命令：

```bash
luna prepare
luna review
luna write
luna run
```

### 要做什么

新增：

```text
pyproject.toml
src/luna/
src/luna/cli.py
```

建议目录：

```text
src/luna/
├── __init__.py
├── cli.py
├── preanalysis/
│   ├── diff_blocks.py
│   ├── language_adapters.py
│   ├── models.py
│   ├── reporting.py
│   ├── rule_recall.py
│   └── review_groups.py
├── rulesets/
│   ├── registry.py
│   ├── sync.py
│   └── lock.py
├── sources/
│   ├── local_commit.py
│   ├── gitlab_mr.py
│   └── github_pr.py
├── agent/
│   ├── runtime.py
│   ├── model_provider.py
│   ├── tools.py
│   └── prompts.py
└── publishers/
    ├── local.py
    ├── gitlab.py
    └── github.py
```

第一阶段可以不一次性移动所有文件，但需要提供稳定 CLI 入口。

### CLI 命令设计

预分析：

```bash
luna prepare \
  --repo-path /path/to/repo \
  --commit-id <sha> \
  --ruleset-registry .luna.rulesets.yaml \
  --ruleset-cache-dir ~/.cache/luna/rulesets
```

审查：

```bash
luna review \
  --repo-path /path/to/repo \
  --commit-id <sha> \
  --provider openai \
  --model <model> \
  --output findings.md
```

写报告：

```bash
luna write \
  --repo-path /path/to/repo \
  --commit-id <sha> \
  --model-name <model> \
  --input-file findings.md
```

一键运行：

```bash
luna run \
  --repo-path /path/to/repo \
  --commit-id <sha> \
  --provider openai \
  --model <model> \
  --output review.md
```

### 兼容策略

保留旧脚本入口一段时间：

```text
scripts/review_commit.py
scripts/write_review_result.py
```

但内部调用新包逻辑，避免两套实现分叉。

### 验收标准

- `pip install .` 后可以执行 `luna --help`。
- `luna prepare` 与当前 `review_commit.py` 输出兼容。
- `luna write` 与当前 `write_review_result.py` 行为兼容。
- 老脚本入口仍可运行。

## Step 5：统一 Local Commit、GitLab MR、GitHub PR 为 `ReviewSource`

### 目标

把不同审查来源归一成一个内部模型，后续预分析和 agent 不关心来源平台。

### 数据结构

```python
@dataclass
class ReviewSource:
    source_type: str  # local_commit | gitlab_mr | github_pull_request
    repo_path: str
    base_sha: str
    head_sha: str
    diff_base_sha: str
    snapshot_sha: str
    source_url: str = ""
    provider_metadata: dict = field(default_factory=dict)
```

### Local commit

输入：

```bash
luna run --repo-path /repo --commit-id <sha>
```

解析：

```text
head_sha = commit_id
base_sha = commit_id^ 或 --base-commit
diff_base_sha = base_sha
snapshot_sha = head_sha
```

### GitLab MR

输入：

```bash
luna run \
  --repo-path /repo \
  --gitlab-mr-url https://gitlab.example.com/group/project/-/merge_requests/123
```

解析：

```text
GitLab API 获取 diff_refs.base_sha/head_sha
base_sha = diff_refs.base_sha
head_sha = diff_refs.head_sha
diff_base_sha = base_sha
snapshot_sha = head_sha
```

### GitHub PR

输入：

```bash
luna run \
  --repo-path /repo \
  --github-pr-url https://github.com/org/repo/pull/123
```

解析：

```text
GitHub API 获取 base/head
本地 git 计算 merge_base = git merge-base base_sha head_sha
base_sha = PR base branch sha
head_sha = PR head sha
diff_base_sha = merge_base
snapshot_sha = head_sha
```

GitHub PR 默认展示 three-dot diff，因此使用 `merge_base..head_sha` 更符合 PR 页面。

### Auto fetch

新增参数：

```bash
--auto-fetch
```

行为：

```text
检查本地是否存在 base/head/diff_base sha
不存在时从 remote fetch
fetch 后再次校验
仍不存在则失败并给出明确错误
```

### 验收标准

- local commit、GitLab MR、GitHub PR 都能生成同结构的 `ReviewSource`。
- 预分析只依赖 `diff_base_sha` 和 `snapshot_sha`。
- 报告中记录 source type、source URL、base/head/diff_base/snapshot sha。

## Step 6：实现最小 CLI Agent Review

### 目标

在 CLI 中完成 AI 审查，而不是依赖 Codex 对话窗口手动审查。

第一版先实现：

```text
单 provider
串行 review group
summary markdown findings
不做复杂 tool-calling
```

### 流程

```text
读取 review_index_<sha>.json
检查 review_group_coverage
按 review_groups 顺序处理
读取 group 的 block packets
构造 prompt
调用模型
得到 findings markdown 或 JSON
汇总所有 group findings
调用 write 逻辑过滤 added_lines
输出 review.md
```

### Provider 配置

建议 CLI 参数：

```bash
--provider openai
--model <model>
--api-key-env OPENAI_API_KEY
--base-url <optional>
```

默认从环境变量读：

```text
OPENAI_API_KEY
MODEL_API_KEY
LUNA_MODEL
```

### 输出格式

第一版可以让模型输出 Markdown，但建议尽快切到结构化 JSON：

```json
{
  "findings": [
    {
      "severity": "high",
      "title": "...",
      "file_path": "...",
      "line_start": 123,
      "line_end": 123,
      "review_track": "rule|role",
      "rule_id": "...",
      "analysis": "...",
      "suggestion": "..."
    }
  ]
}
```

再由本地 renderer 转 Markdown，避免不同模型输出格式不稳定。

### 验收标准

- `luna review` 可以读取已有 pre-analysis 产物并输出 findings。
- 无 finding 时输出明确 “No findings”。
- finding 必须通过 added_lines 校验。
- 报告包含模型名、耗时、规则召回统计。

## Step 7：加入 tool-calling agent loop

### 目标

让 CLI agent 不只是看 starter packet，而是能主动用 `rg_snapshot_search` 对完整 snapshot 取证。

### 工具集合

第一版只需要：

```text
read_review_packet(path)
rg_snapshot_search(pattern, path_glob="")
read_snapshot_file(path, start_line, end_line)
```

核心约束：

- 工具只能访问 materialized snapshot。
- 默认使用 `subprocess.run([...], cwd=snapshot_dir)`，不要拼 shell 字符串。
- 限制每个 block 的查询次数，例如 `query_budget_per_block = 8`。
- 工具结果要截断，避免一次性塞爆上下文。

### Agent loop

```text
模型读取 block packet
模型提出 context request
runtime 执行 rg/read file
结果返回模型
模型形成 suspicion
继续取证或放弃
最终输出 finding / unresolved
```

### 验收标准

- 模型能基于 caller/callee/config/test 搜索结果输出 finding。
- 没有证据的 suspicion 不进入 final findings。
- 工具调用次数受 budget 控制。
- 所有 finding 仍然锚定新增行。

## Step 8：实现 GitHub/GitLab 评论回写 Publisher

### 目标

把本地 Markdown 报告扩展为平台 PR/MR summary comment。

第一版只做 summary comment，不做 inline comment。

### GitHub Publisher

使用 issue comments API，因为 GitHub 的普通 PR timeline comment 属于 issue comment。

输入：

```text
repo_full_name
pull_number
body
token
```

行为：

```text
查找已有 bot comment
如果存在，update
否则 create
```

建议在 comment 中加入 marker：

```markdown
<!-- luna:summary -->
```

这样后续可以更新同一条评论，避免刷屏。

### GitLab Publisher

使用 MR notes API。

输入：

```text
project_id 或 project_path
merge_request_iid
body
token
```

行为同 GitHub：

```text
查找已有 bot note
如果存在，update
否则 create
```

### 验收标准

- GitHub PR 可收到一条 summary comment。
- GitLab MR 可收到一条 summary note。
- 同一个 head_sha 重跑时更新旧评论，而不是新增多条。
- token 不进入报告和日志。

## Step 9：接入 GitHub Actions

### 目标

不部署 webhook 服务，先通过 GitHub Actions 在 PR 事件中自动执行 review。

### 配置文件

```text
.github/workflows/luna.yml
```

示例：

```yaml
name: Luna

on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]

permissions:
  contents: read
  pull-requests: write
  issues: write

jobs:
  luna:
    runs-on: ubuntu-latest
    if: >
      github.event.pull_request.draft == false &&
      github.event.pull_request.head.repo.full_name == github.repository

    steps:
      - name: Checkout PR head
        uses: actions/checkout@v4
        with:
          ref: ${{ github.event.pull_request.head.sha }}
          fetch-depth: 0

      - name: Install dependencies
        run: |
          python3 -m pip install --upgrade pip
          python3 -m pip install luna
          sudo apt-get update
          sudo apt-get install -y ripgrep nodejs npm

      - name: Cache rulesets
        uses: actions/cache@v4
        with:
          path: ~/.cache/luna/rulesets
          key: luna-rules-${{ hashFiles('.luna.yaml', '.luna.rulesets.yaml', '.luna.lock') }}

      - name: Sync rulesets
        env:
          LUNA_RULES_TOKEN: ${{ secrets.LUNA_RULES_TOKEN }}
        run: |
          luna ruleset sync \
            --config .luna.yaml \
            --registry .luna.rulesets.yaml \
            --lock .luna.lock \
            --cache-dir "$HOME/.cache/luna/rulesets"

      - name: Run review
        env:
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
          LUNA_MODEL: ${{ vars.LUNA_MODEL }}
          PR_URL: ${{ github.event.pull_request.html_url }}
        run: |
          luna run \
            --repo-path "$PWD" \
            --github-pr-url "$PR_URL" \
            --ruleset-registry .luna.rulesets.yaml \
            --ruleset-cache-dir "$HOME/.cache/luna/rulesets" \
            --ast-grep-runner local \
            --output review.md \
            --publish github

      - name: Upload review report
        uses: actions/upload-artifact@v4
        with:
          name: luna-report
          path: review.md
```

### 安全边界

第一版只支持同仓 PR：

```text
github.event.pull_request.head.repo.full_name == github.repository
```

原因：

- fork PR 默认拿不到多数 secrets。
- 不建议用 `pull_request_target` 跑不可信代码。

### 验收标准

- 同仓 PR 打开或更新后自动运行 review。
- CI artifact 中有 `review.md`。
- PR 下有一条 bot summary comment。
- fork PR 被跳过或进入安全降级流程。

## Step 10：接入 GitLab CI

### 目标

通过 GitLab merge request pipeline 自动执行 review 并回写 MR note。

### 配置文件

```text
.gitlab-ci.yml
```

示例：

```yaml
stages:
  - review

luna:
  stage: review
  image: python:3.11-bookworm

  rules:
    - if: '$CI_PIPELINE_SOURCE == "merge_request_event"'

  variables:
    GIT_DEPTH: "0"
    LUNA_RULESET_CACHE: "$CI_PROJECT_DIR/.cache/luna/rulesets"

  cache:
    key:
      files:
        - .luna.yaml
        - .luna.rulesets.yaml
        - .luna.lock
    paths:
      - .cache/luna/rulesets

  before_script:
    - apt-get update
    - apt-get install -y git curl jq nodejs npm ripgrep
    - python3 -m pip install --upgrade pip
    - python3 -m pip install luna

  script:
    - |
      if [ "$CI_MERGE_REQUEST_DRAFT" = "true" ]; then
        echo "Skip draft MR"
        exit 0
      fi

    - |
      luna ruleset sync \
        --config .luna.yaml \
        --registry .luna.rulesets.yaml \
        --lock .luna.lock \
        --cache-dir "$LUNA_RULESET_CACHE"

    - |
      MR_URL="${CI_PROJECT_URL}/-/merge_requests/${CI_MERGE_REQUEST_IID}"

      luna run \
        --repo-path "$CI_PROJECT_DIR" \
        --gitlab-mr-url "$MR_URL" \
        --gitlab-token "$GITLAB_REVIEW_TOKEN" \
        --ruleset-registry .luna.rulesets.yaml \
        --ruleset-cache-dir "$LUNA_RULESET_CACHE" \
        --ast-grep-runner local \
        --output review.md \
        --publish gitlab

  artifacts:
    when: always
    paths:
      - review.md
    expire_in: 7 days
```

### CI Variables

需要配置：

```text
OPENAI_API_KEY
LUNA_MODEL
LUNA_RULES_TOKEN
GITLAB_REVIEW_TOKEN
```

建议 `GITLAB_REVIEW_TOKEN` 使用专门的 Project Access Token 或 bot token，只授予需要的 API 权限。

### 注意事项

- GitLab 普通 MR pipeline 中 `CI_MERGE_REQUEST_SOURCE_BRANCH_SHA` 可能为空，不要强依赖它。
- 继续使用 `--gitlab-mr-url` + GitLab API 解析 diff refs 更稳。
- fork MR 的变量和 runner 权限受限制，第一版建议只支持同项目 MR。

### 验收标准

- MR 打开或更新后自动运行 review。
- GitLab artifact 中有 `review.md`。
- MR 下有一条 bot summary note。
- draft MR 被跳过。

## Step 11：后续扩展 Webhook Service

### 目标

在 CI 模式稳定后，再扩展为常驻 webhook 服务，支持集中化 review worker、队列、缓存和跨项目管理。

### 服务结构

```text
Webhook Receiver
  -> 校验 GitHub/GitLab webhook 签名
  -> 解析事件
  -> 写入 ReviewJob

Queue / Job Store
  -> 去重
  -> 状态管理
  -> retry

Review Worker
  -> clone/fetch repo
  -> ruleset sync
  -> luna run
  -> 存 artifact

Publisher
  -> GitHub comment
  -> GitLab note
```

### 数据模型

```python
@dataclass
class ReviewJob:
    provider: str  # github | gitlab
    repo_url: str
    repo_full_name: str
    review_number: int
    base_sha: str
    head_sha: str
    diff_base_sha: str
    trigger: str  # webhook | manual | rerun
    status: str
    attempts: int
```

### 幂等 key

```text
provider + repo + pr/mr number + head_sha + ruleset resolved commits + model
```

同一个 key 已经 review 过时，不重复执行，除非用户显式 rerun。

### 验收标准

- Webhook handler 快速返回，不同步跑 review。
- Worker 异步执行 review。
- 同一个 PR/MR 只保留最新 head 的 review。
- 支持失败重试和状态查询。

## 推荐实施顺序

### 第一阶段：规则配置重构

目标：把动态规则加载机制稳定下来。

任务：

1. 新增 `.luna.yaml` schema。
2. 新增 `.luna.rulesets.yaml` schema。
3. 新增 `rule_context.py`。
4. 移除 `HARNESS.md` 规则读取逻辑。
5. 改造 `review_commit.py` 使用 `ProjectRuleContext`。
6. 输出中记录 project/rulesets/rule source dirs。
7. 补充单仓和 monorepo 测试。

完成后收益：

- 单仓和 monorepo 规则选择逻辑统一。
- 规则加载可排查、可复现。
- 后续 CLI/CI 都能复用。

### 第二阶段：Ruleset CLI

目标：让本地和 CI 都能同步规则源。

任务：

1. 实现 `luna ruleset list`。
2. 实现 `luna ruleset sync`。
3. 实现 `luna ruleset update`。
4. 支持 git/local rulesets。
5. 支持 lock 文件。
6. 支持 token 环境变量。

完成后收益：

- 规则源不再依赖开发者本机手动准备。
- CI 可以稳定拉取规则。

### 第三阶段：CLI 包化

目标：让 `luna` 成为可安装命令。

任务：

1. 新增 `pyproject.toml`。
2. 提供 `luna prepare`。
3. 提供 `luna write`。
4. 保持旧脚本兼容。
5. 修复测试依赖和 import 结构。

完成后收益：

- Skill、CI、本地都调用同一个 CLI。
- 后续 agent runtime 有稳定入口。

### 第四阶段：最小 Agent Review

目标：CLI 能独立调用模型生成报告。

任务：

1. 实现 provider adapter。
2. 实现 review group 串行调度。
3. 实现 prompt 模板。
4. 输出 markdown 或 structured findings。
5. 接入 added_lines 校验。

完成后收益：

- 不依赖 Codex 对话窗口也能完成 review。
- CI 自动 review 成为可能。

### 第五阶段：GitHub/GitLab Adapter 和 Publisher

目标：支持平台 PR/MR 审查和 summary comment 回写。

任务：

1. 实现 GitLab MR source adapter。
2. 实现 GitHub PR source adapter。
3. 实现 GitLab note publisher。
4. 实现 GitHub comment publisher。
5. 支持 comment update marker。

完成后收益：

- 本地、GitLab、GitHub 的审查来源统一。
- review 报告可以自动回写平台。

### 第六阶段：CI 模板

目标：通过 CI 自动触发 review。

任务：

1. 提供 GitHub Actions 示例。
2. 提供 GitLab CI 示例。
3. 支持 ruleset cache。
4. 支持 artifacts。
5. 支持同仓 PR/MR 自动 comment。

完成后收益：

- 不需要部署服务即可自动 review。
- 团队能快速验证自动化价值。

### 第七阶段：Tool-calling 和 Webhook Service

目标：提升审查质量和平台化能力。

任务：

1. 加入 `rg_snapshot_search` tool loop。
2. 加入 query budget。
3. 实现 webhook receiver。
4. 实现 queue/job store。
5. 实现 worker。
6. 实现 rerun 和去重。

完成后收益：

- agent 能主动取证。
- 可以从 CI 模式演进为集中式 review 服务。

## 最小可行版本定义

建议 MVP 边界：

```text
配置:
  .luna.yaml
  .luna.rulesets.yaml

Ruleset:
  local + git
  sync + update

Source:
  local commit
  GitLab MR

Agent:
  单 provider
  串行 review group
  markdown summary

Output:
  local review.md
  GitLab MR summary note

CI:
  GitLab merge_request_event
```

MVP 暂不做：

```text
fork PR/MR 自动带 secrets
pull_request_target
inline comments
required status check
多 provider
复杂 Web UI
webhook service
```

## 需要重点防止的问题

### 1. 规则来源不可复现

风险：

```text
ruleset 使用 main 分支，今天和明天 review 结果不同。
```

解决：

```text
报告记录 resolved commit。
CI 使用 lock 文件或 tag。
```

### 2. 规则配置不可排查

风险：

```text
某个 block 为什么没命中业务规则无法解释。
```

解决：

```text
每个 block 输出 project_name、matched_path_patterns、rulesets、rule_source_dirs、enabled_rule_count。
```

### 3. CI secrets 泄露

风险：

```text
fork PR 通过 workflow 拿到模型 token 或规则仓库 token。
```

解决：

```text
第一版只跑同仓 PR/MR。
不使用 pull_request_target 跑不可信代码。
token 不打印、不写报告。
```

### 4. Agent 幻觉 finding

风险：

```text
模型根据 starter snippet 直接下结论。
```

解决：

```text
finding 必须锚定 added_lines。
有上下文依赖时必须 rg snapshot search。
没有证据的 suspicion 不进 final findings。
```

### 5. Skill 和 CLI 分叉

风险：

```text
Skill 一套规则解析，CLI 一套规则解析。
```

解决：

```text
Skill 只作为 adapter。
规则解析、预分析、写报告全部复用 CLI/core。
```

## 最终交付形态

完成后用户可以通过四种方式使用 `luna`：

### 1. Codex Skill

```text
用户在 Codex 中要求审查 commit/MR/PR
Codex 使用 luna skill
skill 调用 pre-analysis
Codex 根据 packets 审查并写报告
```

### 2. 本地 CLI

```bash
luna run \
  --repo-path /repo \
  --commit-id <sha> \
  --provider openai \
  --model <model> \
  --output review.md
```

### 3. CI 自动审查

```text
PR/MR 更新
CI sync rulesets
CI run review
CI upload artifact
CI comment back
```

### 4. Webhook 服务

```text
GitHub/GitLab webhook
review job queue
worker review
publisher comment
```

这四种接入方式共享同一套核心能力，避免实现分叉。
