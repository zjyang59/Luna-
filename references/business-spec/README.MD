# business-spec — 业务领域规范

本目录以**细粒度**记录各业务领域的规范与检查项，服务于两个核心场景：

1. **代码审查**：`luna` 根据 `config.yaml` 加载对应领域规范，逐条比对代码改动，输出命中检查项与风险等级。
2. **代码编写**：开发者在实现或修改业务逻辑时，可查阅对应子领域文件获取规范约束、示例代码与注意事项，减少低级错误。

## 目录结构

```
business-spec/
├── config.yaml                          # 审查配置：声明本次要加载哪些领域与子领域
├── README.MD
├── business-domain-room/                # 房间领域
│   ├── common.md                        #   房间通用检查项（语义对齐、上报完整性、幂等防重）
│   ├── config.md                        #   房间配置子领域（白名单、多语言、版本化读取）
│   ├── event_trigger.md                 #   房间事件触发子领域（TTL、生命周期、通知次数）
│   ├── list.md                          #   房间列表子领域（排序、兜底、过滤口径）
│   ├── media.md                         #   房间媒体子领域（上麦、主观众、动作上报）
│   ├── pk.md                            #   PK/连线/匹配子领域
│   └── robot.md                         #   机器人子领域（任务防重、Hive 上报、国家码分配等）
├── business-domain-gift/                # 礼物领域
│   └── gift_send.md                     #   送礼子领域（金额校验、事务一致性、幂等等）
└── business-domain-basis/               # 基础领域
    └── user_profile.md                  #   用户资料子领域
```

## config.yaml 格式

```yaml
domains:
  - name: room          # 领域名，与 business-domain-{name}/ 目录对应
    subdomains:
      - robot           # 子领域名，与目录下 {subdomain}.md 文件名对应（不含 .md）
  - name: gift
    subdomains:
      - gift_send
```

审查代理启动时会读取此文件，**仅加载显式声明的领域与子领域**。未在 `config.yaml` 中声明的规范文件不会被自动加载。

## 如何新增规范

1. 在 `business-domain-{领域}/` 下新建 `{子领域}.md`。
2. 按如下模板编写检查项：

```markdown
---
domain: {领域}
subdomain: {子领域}
description: {一句话描述}
---

# {子领域}检查项

## 检查项: {名称}
- **描述**: {该检查项要验证的内容}
- **风险值**: 高 | 中 | 低
- **规范**:
  - {规范条目 1}
  - {规范条目 2}
- **示例**:
  ​```c++
  // 正确 / 错误示例
  ​```
```

3. 在 `config.yaml` 的对应 `domains` 条目中添加新的 `subdomains` 项。
