# Rule Layout

把 ast-grep YAML 规则放在这个目录下。

推荐组织方式：

- `rules/base/cpp/*.yml`
- `rules/base/java/*.yml`
- `rules/base/node/*.yml`
- `rules/business/cpp/room/*.yml`
- `rules/business/cpp/revenue/*.yml`
- `rules/business/cpp/gift/*.yml`
- `rules/business/cpp/basis/*.yml`

语义：

- `base/<language>`：推荐存放通用规则。
- `business/<language>/<domain>`：推荐存放业务规则。
- 实际启用哪些规则由 `.luna.yaml` 的路径匹配和 `.luna.rulesets.yaml` 的 ruleset registry 决定。
- 旧的 `base/*.yml` / `business/*.yml` / `business/<domain>/*.yml` 可继续加载，用于兼容已有规则；新规则不要再放到旧层级。
