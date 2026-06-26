# Luna Agent 改造进度

更新时间：2026-06-24

## Step 1：整理现有 skill 与规则入口

状态：已完成

目标：

- 补齐 Codex agent 元信息，让当前目录可以继续作为 skill 接入。
- 修正文档漂移，明确 ast-grep 规则不再通过 `HARNESS.md` 或 `review_config.yaml` 选择。
- 保留当前预分析链路，但把规则上下文切到 `.luna.yaml` + `.luna.rulesets.yaml`。

已完成：

- 新增 `agents/openai.yaml`，声明 `Luna` 的 agent 展示名、描述和默认调用提示。
- 更新 `SKILL.md`，把规则入口改为 `.luna.yaml` 和 `.luna.rulesets.yaml`。
- 删除运行时 `HARNESS.md` 规则解析模块 `scripts/harness_rules.py`。
- 新增 `scripts/rule_context.py`，负责读取项目规则配置、ruleset registry，并按文件路径选择规则源。
- 更新 `scripts/review_commit.py`，预分析阶段改为从规则上下文加载 ast-grep 规则源。
- 更新 `ast-grep/README.md`、`ast-grep/rules/README.md`、demo README 和模板，避免继续把 `review_config.yaml` 描述成规则索引。
- 新增模板：
  - `templates/luna.yaml`
  - `templates/luna.rulesets.yaml`

当前行为：

- 单仓项目可以只配置 `defaults.rulesets`。
- monorepo 可以配置 `projects[].paths`，按变更文件路径匹配不同 ruleset。
- `HARNESS.md` 不再作为主索引，也没有 fallback 读取逻辑。
- `review_config.yaml` 只保留为旧执行参数/角色配置入口，不再用于 ast-grep 规则选择。

待验证：

- 需要运行 Python 编译检查和单测。
- 当前环境此前缺少 `PyYAML`，如果仍缺依赖，需要先安装项目测试依赖或记录验证限制。

## Step 2：包装成可安装 Python 包，提供 prepare/write CLI

状态：已完成

目标：

- 增加标准 Python 包元信息，支持 `pip install -e .` 或构建 wheel。
- 在不大规模搬迁旧脚本的前提下，提供统一命令入口。
- 先暴露现有预分析与结果写入能力：
  - `luna prepare`
  - `luna write`

已完成：

- 新增 `pyproject.toml`：
  - 包名：`luna`
  - console script：`luna = luna.cli:main`
  - 依赖从 `scripts/requirements.txt` 对齐到项目依赖。
- 新增 `luna/cli.py`：
  - `luna prepare ...` 转发到 `scripts/review_commit.py` 的 `main()`。
  - `luna write ...` 转发到 `scripts/write_review_result.py` 的 `main()`。
  - `luna --help` 输出统一命令帮助。
- 新增 `scripts/__init__.py`，让 legacy scripts 可以随包安装。
- 新增 `scripts/tests/test_cli_entrypoint.py`，覆盖 prepare/write 命令转发和未知命令错误。

实现取舍：

- 暂时不搬迁 `scripts/*.py` 到 `luna/` 包内，避免一次性修改大量 legacy 绝对导入。
- CLI 入口只做薄包装，核心逻辑仍由现有脚本负责。
- 后续如果要长期维护，可以再做一次模块路径迁移，把 `scripts` 拆成正式内部包。

验证：

```bash
python3 -m py_compile luna/cli.py scripts/review_commit.py scripts/rule_context.py scripts/write_review_result.py scripts/tests/test_cli_entrypoint.py
python3 -m unittest scripts.tests.test_cli_entrypoint
python3 -m luna.cli --help
```

结果：

- 编译检查通过。
- CLI 入口单测 3 个通过。
- `python3 -m luna.cli --help` 可以正常输出帮助。

## Step 3：新增 `luna review` 串行 AI review

状态：已完成

目标：

- 在 `prepare` 已生成 `.code-review/review_index_*.json` 和 block packets 的前提下，新增真正调用模型的本地 review 命令。
- 初版只做单 provider、串行 review group、Markdown 输出。
- 先不实现 tool-calling；上下文扩展留到 Step 4。

已完成：

- 新增 `luna/review_agent.py`。
- 新增 CLI 子命令：
  - `luna review`
- 支持输入：
  - `--repo-path`
  - `--commit-id`
  - `--index-file`
  - `--max-groups`
  - `--dry-run`
- 支持 provider：
  - `--provider openai-compatible`
  - `--base-url`，默认读取 `LUNA_BASE_URL` / `OPENAI_BASE_URL`，否则使用 `https://api.openai.com/v1`
  - `--api-key`，默认读取 `LUNA_API_KEY` / `OPENAI_API_KEY`
  - `--model`，默认读取 `LUNA_MODEL` / `OPENAI_MODEL`
- 输出：
  - 默认写入 `<repo>/.code-review/ai_review_<commit>.md`
  - 可用 `--output-file` 指定路径
- review 流程：
  1. 读取 `review_index_*.json`。
  2. 按 `review_groups` 顺序串行处理。
  3. 读取每个 group 的 block packet markdown。
  4. 构造 system/user prompt。
  5. 调用 openai-compatible chat completions endpoint。
  6. 合并每个 group 的输出为一个 Markdown 报告。

实现取舍：

- 初版使用标准库 `urllib.request`，不强制引入某个厂商 SDK。
- Provider 协议按 OpenAI-compatible `/chat/completions` 设计，方便接入 OpenAI、兼容网关或私有模型服务。
- `review` 只生成报告草稿；最终归档和 added-lines 校验仍通过 `luna write` 完成。
- 目前模型只能读取 prepare 产出的 packet 内容，不能主动请求额外上下文；这正是 Step 4 要补的 tool-calling agent loop。

验证：

```bash
python3 -m py_compile luna/cli.py luna/review_agent.py scripts/tests/test_cli_entrypoint.py scripts/tests/test_review_agent.py
python3 -m unittest scripts.tests.test_cli_entrypoint scripts.tests.test_review_agent
```

结果：

- 编译检查通过。
- CLI/review agent 单测 8 个通过。

## Step 4：新增 `rg_snapshot_search` tool-calling agent loop

状态：已完成

目标：

- 让模型在 review group 审查过程中可以主动请求额外上下文。
- 初版只开放一个受控工具：`rg_snapshot_search`。
- 工具只搜索 prepare 阶段物化出的 snapshot，不允许模型执行任意命令。

已完成：

- 在 `luna/review_agent.py` 中新增 `RgSnapshotSearchTool`。
- 新增 `luna review --enable-tools`：
  - 默认不开启工具调用，保证兼容不支持 tool calling 的 provider。
  - 开启后，模型可以调用 `rg_snapshot_search`。
- 新增参数：
  - `--enable-tools`
  - `--max-tool-rounds`
  - `--tool-timeout`
- Provider 请求支持 OpenAI-compatible `tools` / `tool_calls` 消息循环。
- 工具参数限制：
  - `pattern`
  - `path_glob`
  - `max_results`
  - `context_lines`
- 工具执行策略：
  - 使用 `subprocess.run([...])` 参数数组调用 `rg`。
  - 不经过 shell。
  - 限制 timeout、最大结果数和最大输出字符数。
  - 工具搜索目录固定为 review index 中的 `snapshot_dir`。

实现取舍：

- 工具默认关闭，需要显式传 `--enable-tools`。
- 初版只支持同步串行 tool loop；并发和缓存留到 Step 5。
- 当前只实现 `rg_snapshot_search`，不开放文件写入、git 操作或任意 shell。

验证：

```bash
python3 -m py_compile luna/review_agent.py scripts/tests/test_review_agent.py
python3 -m unittest scripts.tests.test_review_agent scripts.tests.test_cli_entrypoint
python3 -m luna.cli review --help
```

结果：

- 编译检查通过。
- review agent / CLI 单测 10 个通过。
- `luna review --help` 展示 `--enable-tools`、`--max-tool-rounds`、`--tool-timeout`。

## Step 5：并发、缓存、GitLab 回写、CI 集成

状态：已完成基础版本

目标：

- 让 `review` 命令可以处理较大的 PR/MR。
- ruleset 可以在 CI 中从 git 源同步。
- GitLab MR 可以自动评论回写。
- 提供 GitLab CI 和 GitHub Actions 的接入样例。

已完成：

- `luna review` 新增并发参数：
  - `--concurrency`
- `luna review` 新增 group 输出缓存：
  - `--cache`
  - `--cache-dir`
  - 默认 cache 目录：`<repo>/.code-review/review-cache/`
- 新增 `luna ruleset sync`：
  - 读取 `.luna.rulesets.yaml`
  - 跳过 `source: local`
  - 同步 `source: git` 到 cache 目录
  - 默认 cache 目录：`~/.cache/luna/rulesets`
- 新增 `luna publish-gitlab`：
  - 读取 `ai_review_<commit>.md`
  - 使用 GitLab API 创建 MR note
  - 支持 `--gitlab-token` 或 `GITLAB_TOKEN` / `GITLAB_PRIVATE_TOKEN` / `PRIVATE_TOKEN`
- 新增 CI 样例：
  - `ci/gitlab/luna.gitlab-ci.yml`
  - `ci/github/luna.yml`
- 新增 CI 文档：
  - `docs/ci-integration.md`

实现取舍：

- GitLab 回写先做 MR 顶层 note，不做 diff inline comment。
- GitHub Actions 样例先产出 artifact，不做 PR 评论回写；后续可新增 `publish-github`。
- 并发粒度是 review group，不拆 block 内部任务。
- cache 粒度是 group prompt + model + provider + tools 开关，不缓存 prepare 阶段的 ast-grep 结果。
- `ruleset sync` 初版只处理 git 源；远端管理页面/规则 UI 仍是后续工作。

验证：

```bash
python3 -m py_compile luna/cli.py luna/review_agent.py luna/ruleset_cli.py luna/gitlab_publish.py scripts/tests/test_cli_entrypoint.py scripts/tests/test_review_agent.py scripts/tests/test_ruleset_cli.py scripts/tests/test_gitlab_publish.py
python3 -m unittest scripts.tests.test_cli_entrypoint scripts.tests.test_review_agent scripts.tests.test_ruleset_cli scripts.tests.test_gitlab_publish
python3 -m luna.cli ruleset --help
python3 -m luna.cli publish-gitlab --help
python3 -m luna.cli review --help
python3 -m compileall -q luna scripts
```

结果：

- 编译检查通过。
- 新增 CLI/review/GitLab publish 单测通过。
- 当前本机 Python 环境缺少 `PyYAML`，因此 `ruleset sync` 的依赖型单测被跳过 1 个；安装包依赖后该测试应运行。
- `compileall` 通过。

## Step 6：命名迁移到 Luna

状态：已完成

目标：

- 把对外 skill 名和 CLI 主命令从 `luna` 改成更短的 `luna`。
- 保留旧命令作为兼容 alias，避免已有本地脚本和 CI 立即失效。

已完成：

- `SKILL.md` frontmatter 改为：
  - `name: luna`
- `agents/openai.yaml` 改为：
  - `display_name: Luna`
  - `default_prompt` 使用 `$luna`
- `pyproject.toml` 新增主 console script：
  - `luna = "luna.cli:main"`
- 保留兼容 alias：
  - `luna = "luna.cli:main"`
- CLI help 改为：
  - `usage: luna <command> [args]`
- 子命令 help 改为：
  - `luna review`
  - `luna ruleset`
  - `luna publish-gitlab`
- 模型环境变量优先使用：
  - `LUNA_API_KEY`
  - `LUNA_MODEL`
  - `LUNA_BASE_URL`
- 旧环境变量仍作为 fallback：
  - `LUNA_API_KEY`
  - `LUNA_MODEL`
  - `LUNA_BASE_URL`
- ruleset cache 默认目录改为：
  - `~/.cache/luna/rulesets`
- CI 样例改为使用 `luna` 命令和 `LUNA_*` 变量。
- CI 样例文件重命名：
  - `ci/gitlab/luna.gitlab-ci.yml`
  - `ci/github/luna.yml`
- 使用指引更新：
  - `docs/usage-guide.md`

保留不变：

- 内部 Python 模块名仍为 `luna`，避免大范围 import 迁移。
- 规则配置文件仍为 `.luna.yaml` 和 `.luna.rulesets.yaml`，避免破坏已有项目配置。

验证：

```bash
python3 -m luna.cli --help
python3 -m luna.cli review --help
python3 -m luna.cli ruleset --help
python3 -m luna.cli publish-gitlab --help
python3 -m py_compile luna/cli.py luna/review_agent.py luna/ruleset_cli.py luna/gitlab_publish.py scripts/review_commit.py scripts/rule_context.py scripts/tests/test_review_agent.py
python3 -m unittest scripts.tests.test_cli_entrypoint scripts.tests.test_review_agent scripts.tests.test_gitlab_publish
python3 -m unittest scripts.tests.test_ruleset_cli
```

结果：

- CLI help 已显示 `luna`。
- 编译检查通过。
- 15 个 CLI/review/GitLab publish 单测通过。
- ruleset CLI 测试因当前环境缺少 `PyYAML` 跳过 1 个，符合预期。
