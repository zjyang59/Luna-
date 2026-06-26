# ast-grep Rules

这个目录存放 Luna 的 ast-grep YAML 规则。

当前约定：

- 通用规则按语言放在 `rules/base/<language>/` 下，例如 `rules/base/cpp/`、`rules/base/java/`、`rules/base/node/`。
- 业务规则按语言和业务域放在 `rules/business/<language>/<domain>/` 下，例如 `rules/business/cpp/room/`、`rules/business/cpp/revenue/`、`rules/business/cpp/gift/`、`rules/business/cpp/basis/`。
- 旧的 `rules/base/*.yml`、`rules/business/*.yml` 与 `rules/business/<domain>/*.yml` 仍可加载；新规则优先使用分层目录。
- 每条规则都应包含稳定的 `id`。
- 建议在 `metadata` 中补充审查所需信息，运行时会尽量透传到 `MatchedRule`：
  - `title`
  - `severity`
  - `kind`
  - `category`
  - `language`
  - `domain`
  - `subdomain`
  - `checks`
  - `required_context`

加载规则时：

- 运行时不再从 `review_config.yaml` 推导 ast-grep 规则。
- 项目通过 `.luna.yaml` 按文件路径选择 ruleset。
- ruleset 名称通过 `.luna.rulesets.yaml` 解析到本地或已同步的规则目录。
- `base/<language>` 和 `business/<language>/<domain>` 只是推荐的规则仓库内部组织方式，是否启用取决于当前文件命中的 ruleset。
- `language` 优先读取 YAML 顶层 `language` / `metadata.language`，缺失时可从 `base/<language>` 或 `business/<language>/<domain>` 路径推导。
- `domain` 优先读取 `metadata.domain`，缺失时可从 `business/<language>/<domain>` 或旧的 `business/<domain>` 路径推导。

推荐结构：

```yaml
id: gift.gray.compat_fallback
language: Cpp
rule:
  any:
    - kind: if_statement
    - kind: call_expression
message: gray switch nearby logic
severity: warning
metadata:
  title: 灰度开关附近逻辑需要检查兼容与回退
  kind: pattern_context
  category: business
  domain: gift
  subdomain: gray_release
  severity: high
  checks:
    - 灰度开关开启与关闭语义必须一致
    - 缺省数据时需要有旧路径 fallback
  required_context:
    control_flow: true
    callee_definition: false
```

运行时只会把“命中新增行”的结果作为有效召回。
