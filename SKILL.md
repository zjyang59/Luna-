---
name: luna
description: "对指定 git commit、GitLab MR 或 GitHub PR 做历史快照 diff、AST diff block 拆分、基于 .luna.yaml / ruleset registry 的 ast-grep 规则召回，并生成双轨 AI 审查包：规则真实性审查 + 角色目标开放审查。上下文不由 evidence_packs 预先喂满，AI 应通过 rg 搜索完整 commit snapshot 取证。review_groups 调度和包结构是语言无关的；具体语言能力取决于 language adapter 与 ast-grep ruleset 覆盖。"
---

# Luna

## 核心边界

v3 把“定位、召回、调度、审查、取证”分开：

- **AST**：把 diff 定位成 `review_blocks` / `review_entries`，记录新增行、作用域、added calls、symbols。AST block 是事实锚点，不是审查边界。
- **ast-grep 规则**：召回候选规则和定位高风险新增行。规则命中是 recall signal，不是违规证明。
- **review_groups**：只做审查调度。它基于已有结构化信号（规则命中、`review_plan`、大块/普通/无新增行、文件/语言/作用域）合并过细的 `review_blocks`，不根据业务关键词或语言关键词下风险结论。
- **AI 审查**：分两条线执行：规则真实性审查（判断 `matched_rules` 是否真的违反）和角色目标开放审查（例如 Bug / 行为风险审查）。
- **rg snapshot search**：负责取证。AI 必须对完整 commit snapshot 使用 `rg` 查 definition、callers、callees、调用链、字段读写、锁影响、配置、协议和测试。
- **evidence_packs**：只是 starter context，不能当作上下文边界。

最终 finding 必须锚定 `review_blocks[*].added_lines`。历史上下文只能作为证据链。

## 语言适配

语言相关逻辑集中在 `scripts/language_adapters.py`：

- registry 负责文件后缀、语言别名、tree-sitter parser 和 ast-grep language 名称。
- adapter 把各语言 AST 翻译为统一的 `AstFileContext` / `ReviewBlock.ast_summary`。
- 主流程只消费统一字段，例如 `scope_kind`、`scope_name`、`added_calls`、`qualified_scope_name`、`semantic_markers`、`context_query_hints`。
- 新增语言时扩展 adapter 和对应 ast-grep ruleset，不把语言节点名或特例写回主流程。

## 适用场景

- 用户提供 `repo_path` + `commit_id`，希望审查历史 commit。
- 用户提供 `repo_path` + GitLab MR URL，希望审查 MR 当前 source diff。
- 用户提供 `repo_path` + GitHub PR URL，希望审查 PR 当前 source diff。
- 需要保证上下文来自该 commit / MR head 的完整快照，而不是当前工作区。
- 需要按项目路径匹配 `.luna.yaml` 中声明的 rulesets，并从 ruleset registry 加载 ast-grep YAML 规则。
- 需要 ast-grep YAML 规则召回，但不希望 AI 被规则或 starter evidence 限制。
- 需要 AI 围绕新增行自主用 `rg` 查询 caller/callee/定义/字段/锁/配置/协议等上下文。

## 总体流程

整个 skill 分三段。不要把三段混成一个脚本职责。

1. **预分析脚本**：`review_commit.py` 只生成审查包，不直接调用模型。
2. **AI 审查**：AI 从 `review_index` 开始，按 `review_groups` 读取 block packets，结合 `rg` 对完整 snapshot 取证。
3. **最终写入与清理**：用 `write_review_result.py` 写最终报告、过滤不命中新增行的 findings，并清理 snapshot / docker staging 等运行时产物。

## 预分析脚本流程

`review_commit.py` 的职责到“产出预分析包”为止：

1. 校验 `repo_path` 与 commit/MR 参数。
   - 历史 commit：使用 `--commit-id`，必要时解析 `base_commit`。
   - GitLab MR：使用 `--gitlab-mr-url`，通过 GitLab API 获取 `diff_refs.base_sha` 和 `diff_refs.head_sha`。
2. 导出完整 snapshot：
   - 历史 commit：snapshot 为 `commit_id`。
   - GitLab MR：snapshot 为 MR `head_sha`，diff 为 `base_sha..head_sha`。
3. 读取历史 diff / MR diff 涉及的文件。
4. 用 AST 把 diff 拆成 `review_blocks`，再生成 `review_entries`。
5. 读取 `.luna.yaml`，按每个 block 的文件路径匹配 project rulesets；未命中 project 时使用 `defaults.rulesets`。
6. 读取 `.luna.rulesets.yaml` 或显式传入的 ruleset registry，把 ruleset 展开为本地 ast-grep YAML 目录。
7. 物化本轮有效 ast-grep 配置目录，按系统选择 ast-grep runner 扫描 diff 涉及的 snapshot 文件并召回规则，生成 `matched_rules` / `rule_review_targets`。
8. 生成 `context_query_protocol`，默认 primary backend 为 `rg_snapshot_search`，范围是完整 snapshot。
9. 基于已有结构化信号生成 `review_groups` 和 `review_group_coverage`。
10. 写出完整 JSON / Markdown、轻量 `review_index`、以及按 block 拆分的 packet。

预分析脚本不会判断最终问题是否成立，也不会输出最终 findings。

## 执行预分析

历史 commit：

```bash
python3 skills/common/luna/scripts/review_commit.py \
  --repo-path /path/to/repo \
  --commit-id <commit_id>
```

GitLab MR source-diff：

```bash
python3 skills/common/luna/scripts/review_commit.py \
  --repo-path /path/to/repo \
  --gitlab-mr-url "https://git.sysop.bigo.sg/<group>/<project>/-/merge_requests/<iid>"
```

安装依赖：

```bash
python3 -m pip install -r skills/common/luna/scripts/requirements.txt
```

## GitLab MR Token

GitLab MR 模式会按以下优先级读取 token：

1. `--gitlab-token`
2. 环境变量 `GITLAB_TOKEN` / `GITLAB_PRIVATE_TOKEN` / `PRIVATE_TOKEN`
3. `~/.code-review-auth.json` 中按 GitLab host 匹配的 token
4. 交互式终端中提示输入并保存

约束：

- 没有 token 时不要先匿名请求 GitLab；先让用户提供 token，或让用户在交互式终端运行一次命令完成保存。
- token 只保存到 `~/.code-review-auth.json` 或 `--gitlab-auth-file` 指定位置，不写入 `.code-review/*.json` / Markdown 审查产物。
- 非交互环境可显式传入并保存：

```bash
python3 skills/common/luna/scripts/review_commit.py \
  --repo-path /path/to/repo \
  --gitlab-mr-url "https://git.sysop.bigo.sg/<group>/<project>/-/merge_requests/<iid>" \
  --gitlab-token <token> \
  --save-gitlab-token
```

GitLab MR 当前只支持 `source-diff`：

- `diff = diff_refs.base_sha..diff_refs.head_sha`
- `snapshot = diff_refs.head_sha`
- `rg_snapshot_search` 搜索 head snapshot 的完整仓库
- finding 仍必须锚定 MR diff 的新增行

## ast-grep Runner

runner 选择规则：

- Linux 默认使用 Docker runner。
- 非 Linux 默认使用本机 local runner，并自动安装指定版本的 `@ast-grep/cli`。
- 非 Linux 禁止创建或复用 Docker ast-grep runner；显式传 `--ast-grep-runner docker` 会失败。
- 可在任意系统显式传 `--ast-grep-runner local` 使用本机 ast-grep。

Docker runner 仅在 Linux 上启用：

- 默认容器名：`ast-checker-<user>`。
- 默认宿主机挂载根目录：`/data/<user>/ast`。
- 容器挂载点：`/workspace`。
- 每次 review 使用独立工作目录：`/data/<user>/ast/<pid>`。

默认启动流程：

1. 判断是否存在 `ast-checker-<user>` 容器。
2. 不存在时先拉取 `harbor.bigo.sg/compile/ast-checker:0.0.1`，再创建同名长驻容器。
3. 创建容器时必须挂载 `/data/<user>/ast:/workspace:rw`。
4. 容器存在但未运行时启动；容器存在但挂载不符合当前用户 `/data/<user>/ast -> /workspace` 时拒绝复用。

如需复用其他容器，可显式传 `--ast-checker-container <name>`；该容器仍必须挂载当前用户 `/data/<user>/ast` 到 `/workspace`。

local runner 会先检查 `ast-grep --version`；版本不匹配或未安装时执行：

```bash
npm install -g @ast-grep/cli@<version>
```

## 规则加载

规则选择只由结构化配置和 ruleset registry 决定；不要读取 Markdown 文档作为规则索引。

项目配置文件位于仓库根目录，默认文件名为 `.luna.yaml`。它只负责描述“哪些路径使用哪些 rulesets”：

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
```

Ruleset registry 默认文件名为 `.luna.rulesets.yaml`。它负责描述 ruleset 的来源：

```yaml
schema_version: 1

rulesets:
  cpp-base:
    source: local
    path: ~/.cache/luna/rulesets/cpp-base/yml

  business-gift:
    source: git
    repo: https://gitlab.example.com/review-rules/business-gift.git
    ref: main
    rules_path: yml
```

规则加载行为：

- `projects[].paths` 命中某个文件时，该文件对应的 block 使用该 project 的 `rulesets`。
- 未命中任何 project 时，使用 `defaults.rulesets`。
- ruleset 展开为一个或多个本地 `yml/` 规则目录；CI 中必须先同步远端 ruleset 到本地缓存。
- 可以合并本轮所有规则目录做 ast-grep 扫描，但最终 `matched_rules` 必须按 block 所属 rulesets 的 `allowed_rule_ids` 过滤。
- 预分析输出必须记录每个 block 的 `project_name`、`matched_path_patterns`、`rulesets`、`rule_source_dirs` 和 `enabled_ast_grep_rule_count`，方便排查规则加载问题。
- `review_roles` 仍默认启用 `bug_behavior`。

## 预分析输出

输出到 `<repo_path>/.code-review/`：

- `code_review_<commit>.json`
- `code_review_<commit>.md`
- `review_index_<commit>.json`
- `blocks/<commit>/<generated-name>.json`
- `blocks/<commit>/<generated-name>.md`
- `snapshots/<commit>/`
- `effective-rules/<commit>/`

不要手工拼 block packet 文件名。packet 文件名会带序号和 sanitize 后的 block id；必须从 `review_index.review_groups[*].block_packet_paths` 或 `review_index.blocks[*].json_path` 读取。

`snapshots/<commit>/` 是临时完整快照，`effective-rules/<commit>/` 是本轮物化的 ast-grep 临时规则目录。审查完成后必须删除这两个目录；其他 JSON / Markdown / block packet 产物保留用于追溯。

如果只执行预分析或重跑预分析而不调用 `write_review_result.py`，也必须在本轮结束前手动清理：

```bash
rm -rf "<repo_path>/.code-review/snapshots/<commit>"
rm -rf "<repo_path>/.code-review/effective-rules/<commit>"
```

同时根据 `code_review_<commit>.json` 中的 `context_query_protocol.backend_options.rg_snapshot_search.host_staged_snapshot_root` 和 `runner_info.docker_ast_root` 清理对应 docker staging 目录。

## 加载原则

- 首读 `review_index_<commit>.json`。
- 通常不要一次性读入 `code_review_<commit>.json`；它是完整兼容产物，体积可能很大。
- 按 `review_index.review_groups` 选择调度单元，再读取该 group 的 `block_packet_paths`。
- block packet 包含 `review_entry`、`review_block`、`rule_review_targets`、`matched_rules`、`role_review_targets`、`context_query_protocol`、`analysis_context`、`review_group` 和 starter-only `evidence_pack`。
- subagent 并行审查时只传对应 review group 的 block packets 和必要全局说明，不传完整 `code_review_<commit>.json`。

关键字段：

- `review_entries`：审查入口，包含新增行、added calls、changed symbols、context query hints。
- `review_blocks`：事实锚点，包含 diff/snippet/added_only_snippet 和 `added_lines`。
- `matched_rules`：每个 block 的 ast-grep 召回规则。
- `rule_review_targets`：规则真实性审查目标，默认等同于 `matched_rules`。
- `role_review_targets`：角色目标审查配置。
- `context_query_protocol`：上下文查询协议；Docker runner 下会包含可复制的 `backend_options.rg_snapshot_search.command_template`。
- `review_plan`：单 block 的基础调度信息，例如 `parallel_review`。
- `review_groups`：调度分组。完整 JSON 中包含基础 group 字段；`review_index.review_groups[*].block_packet_paths` 额外提供该 group 的 packet 路径。
- `review_group_coverage`：校验所有 `review_blocks` 是否被 group 覆盖一次，包含 `missing_blocks`、`duplicate_blocks`、`unknown_blocks`。
- `rule_recall_stats`：规则召回统计。
- `review_source`：本地 commit、GitLab MR 或 GitHub PR 元数据，不包含 token。

## AI 审查协议

AI 读取预分析产物后，按 review group 执行：

1. 读取 `review_index_<commit>.json`，确认 snapshot、查询协议、角色、groups 和 block 摘要。
2. 检查 `review_group_coverage`；如果存在 missing / duplicate / unknown blocks，回退到 `blocks` 列表逐块审查。
3. 优先审查 `P0/full`、`P1/full` group；`P2/standard` 可按文件批量审查；`P3/skip` 只做快速确认。
4. 读取目标 group 的 `block_packet_paths`。
5. 对每个 block packet，以 `review_entry` 作为入口，以 `review_block.added_lines` 作为 finding 锚点。
6. 对 `rule_review_targets` 做规则真实性判断：规则命中只是召回，不是证明。
7. 对 `role_review_targets` 做目标导向开放审查。
8. 判断依赖上下文时，用 `rg_snapshot_search` 对完整 snapshot 查询 definition、callers、callees、调用链、字段读写、锁、配置、协议和测试。
9. 先形成 suspicion，再取证升级为 finding；没有证据的 suspicion 只能标记 unresolved，不能输出为 finding。
10. finding 的违反位置必须命中对应 block 的 `added_lines`。

推荐 suspicion 结构：

```json
{
  "block_id": "<review block id>",
  "added_line_anchor": "2686",
  "review_track": "rule|role",
  "role_id": "bug_behavior",
  "risk_type": "concurrency|state|compatibility|data_consistency|lifecycle|product_semantics|other",
  "suspicion": "新增调用可能引入已持锁路径下的重入加锁",
  "current_evidence": "新增行调用 isOwnerOnline()",
  "missing_context": "需要确认 callee 是否加锁，以及 caller 是否已持有同一把锁",
  "context_requests": [
    {"type": "rg", "query": "GroupInfo::insertOnlineUserList", "focus": ["callee", "lock", "side_effect"]},
    {"type": "rg", "query": "insertOnlineUserList\\(", "focus": ["callers", "lock"]}
  ]
}
```

## Finding 格式

每条 finding 使用：

```text
#### [严重程度] 问题简述

- **命中规范**: `<spec_file>` → `<检查项名称>`，或 `[规范外发现]`
- **规范要求**: 命中规则的具体要求；规范外发现写“当前无已匹配规范”
- **违反位置**: 文件路径 + 行号范围，必须命中 added_lines
- **问题分析**: 说明新增行如何结合上下文形成风险
- **修复建议**: 具体修改方案
- **规则补充建议**: 规范外发现必填
```

规则审查输出必须标注 `rule_id` 和来源文件。角色目标审查发现如果不属于已匹配规则，必须标注 `[规范外发现]`。

## 最终写入与清理

AI 完成审查后，优先使用 `write_review_result.py`：

```bash
python3 skills/common/luna/scripts/write_review_result.py \
  --repo-path /path/to/repo \
  --commit-id <commit_id> \
  --model-name <model_name> \
  --input-file /path/to/final_findings.md
```

该脚本会：

- 把最终 Markdown 写入 `<repo_path>/.code-review/review_result/`。
- 注入规则召回统计和 AI review timing（如果存在）。
- 按 `review_blocks[*].added_lines` 过滤违反位置不命中新增行的 findings。
- 打印过滤后的最终 Markdown 到 stdout，AI 必须在对话窗口输出同一份 finding 内容。
- 清理本轮 snapshot、host staged snapshot 和隔离的 docker ast 工作目录。
- 清理本轮 `effective-rules/<commit>/` 临时规则目录；只清理 repo 内 `.code-review/effective-rules/` 下的本轮目录，不删除规则源目录或本地 ruleset cache。

只有未使用 `write_review_result.py` 时，才需要手动清理。常见场景包括：只重跑预分析验证规则召回、审查中途停止、没有最终 findings 需要写入、或临时 commit 仅用于调试。

```bash
rm -rf "<repo_path>/.code-review/snapshots/<commit>"
rm -rf "<repo_path>/.code-review/effective-rules/<commit>"
```

如果预分析包中存在 `context_query_protocol.backend_options.rg_snapshot_search.host_staged_snapshot_root`，也要清理对应 host staging 目录；如果存在 `runner_info.docker_ast_root`，也要清理本轮隔离的 docker ast 工作目录。清理 snapshot 前必须确认没有仍在运行的审查子任务或命令会继续读取该 snapshot。

## 并行审查

优先按 `review_groups` 分发，而不是按原始 block 数量分发。这样可以把 AST 拆得过细的 50+ 个 block 合并为更少的审查任务。

建议：

- 优先分发 `review_groups[*].review_depth=full` 的 group。
- 并发控制在 4-8 个，单批最多 8-12 个 group。
- 遇到模型/平台限流时降级为串行或小批次。

subagent prompt 应包含：

- 对应 review group 的 `block_ids`、`priority`、`review_depth`、`merge_reason`。
- group 内每个 block 的 `review_entry`。
- group 内每个 block 的 `rule_review_targets[block_id]`。
- 全局 `role_review_targets`。
- `context_query_protocol`。
- 可选 `evidence_packs[block_id]`，并明确它只是 starter context。
- 明确要求使用 `rg` 搜索完整 snapshot 补上下文。
- 输出格式和 added_lines 锚定要求。

主 agent 汇总结果时，需要保留规则溯源，并单独统计 `[规范外发现]`，作为后续补充 ast-grep 规则或规范文档的候选输入。

## 注意事项

- 历史 commit 审查必须优先读取 `.code-review/snapshots/<commit>/`，不要用当前工作区替代。
- `.code-review/snapshots/<commit>/` 和 `.code-review/effective-rules/<commit>/` 是临时运行目录，不是长期审查产物；每次 review 或预分析调试结束前都必须删除。
- 即使没有调用 `write_review_result.py`，也必须保留 JSON/Markdown/block packet 产物并清理 snapshot、effective-rules、host staged snapshot 和 docker ast root。
- `tree_sitter` 是强依赖；缺失时脚本会失败。
- `rg` 查询结果是证据线索，不是 finding 本身；最终结论仍要由 AI 结合代码证据判断。
- `write_review_result.py` 会按 `review_blocks[*].added_lines` 过滤最终 findings；违反位置不命中新增行的发现不会写入最终报告。
