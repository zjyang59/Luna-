# 业务开发 Review Checklist

> 来源：
> - [方案&代码 checklist](http://wiki.bigo.sg:8090/pages/viewpage.action?pageId=128778524)
> - [checklist 清单](http://wiki.bigo.sg:8090/pages/viewpage.action?pageId=1347752592)

---

## 1. 风控

**检查点：**
- [ ] 客户端请求不可信，重复发起是否能正常处理（幂等）
- [ ] 用户是否可绕过客户端限制直接发起请求（如按钮置灰但后端未校验）
- [ ] 业务逻辑是否存在被盗刷风险（如先到先得的奖励未限制同一 uid 领取次数）

**风险值：** 高

**解决方案：**
- 所有请求在服务端做幂等校验，不依赖客户端状态
- 对高价值接口增加 uid 维度的频率限制（`freq_limiter`）
- 奖励领取类接口加 uid 维度计数器或分布式锁防重

**最小示例：**
```cpp
// ✓ 正确：服务端校验 uid 维度领取次数
bool CanClaim(uint64_t uid) {
    int64_t count = redis_client.IncrBy("claim_cnt:" + uid, 1);
    return count <= kMaxClaimPerUser;
}

// ✗ 错误：仅依赖客户端传入的 "已领取" 标记
bool CanClaim(const Request& req) {
    return !req.already_claimed();  // 客户端可伪造
}
```

---

## 2. 并发与幂等

**检查点：**
- [ ] 是否评估了业务量，请求是查 DB 还是 Redis，DB 能否抗住读写量
- [ ] 并发请求是否有加锁或去重处理
- [ ] 多次 req/res 是否做了去重（如重试场景下瞬间收到多个相同 res）
- [ ] 优先使用分布式锁，而非进程内锁（进程重启时保证数据一致性）
- [ ] 优先使用框架提供的 uid barrel，而非自建锁数组

**风险值：** 高

**解决方案：**
- 使用 `live_comm` 提供的分布式锁（`global_lock`）替代进程内 `std::mutex`
- 使用框架 uid barrel 做 uid 级并发串行化，参考 [brpc bigo版uid barrel和锁相关](http://wiki.bigo.sg:8090/pages/viewpage.action?pageId=17203224)
- 发奖、扣款等写操作必须保证幂等（相同 orderId 多次调用结果一致）

**最小示例：**
```cpp
// ✓ 正确：分布式锁防并发
GlobalLock lock("reward_lock:" + order_id);
if (!lock.TryLock(kLockTtlMs)) {
    return ERR_CONCURRENT;
}
// ... 业务逻辑 ...

// ✗ 错误：进程内锁，多实例部署时无效
std::mutex g_mutex;
std::lock_guard<std::mutex> lk(g_mutex);
```

---

## 3. 发奖与货币

**检查点：**
- [ ] 发奖 orderId 是否保证业务唯一性（幂等性）：同一计算周期多次结算生成的 orderId 应相同
- [ ] 对于积分类业务，需确认是按主播收到的金豆还是用户送出的钻石计算
- [ ] 实际操作货币或发奖时，是否先进行本地流水或订单状态变更，再调用外部接口
- [ ] 库存的操作是否存在多点写（多个服务/实例同时写同一库存，需确认有幂等或加锁保护）

**风险值：** 高

**解决方案：**
- orderId 由业务周期标识 + uid 等稳定字段组合生成，避免使用随机数或时间戳
- 发奖前查询 orderId 是否已存在，存在则直接返回成功（幂等）
- **若存在本地流水或订单状态，必须先落本地流水/更新订单状态，再调用发奖或货币接口**：本地记录写成功后再调外部接口，确保外部调用失败时可通过本地状态重试或回滚

**最小示例：**
```cpp
// ✓ 正确：orderId 由周期+uid 确定性生成
std::string MakeOrderId(uint64_t uid, int32_t cycle_id) {
    return "reward_" + std::to_string(cycle_id) + "_" + std::to_string(uid);
}

// ✗ 错误：含随机/时间戳，重试时 orderId 不同，导致重复发奖
std::string MakeOrderId(uint64_t uid) {
    return "reward_" + std::to_string(uid) + "_" + std::to_string(GetNowMs());
}

// ✓ 正确：先写本地订单状态，再调发奖接口
int ProcessReward(uint64_t uid, const std::string& order_id, int64_t amount) {
    // Step 1: 本地订单状态置为 "处理中"
    int ret = db.Execute(
        "INSERT INTO reward_orders(order_id, uid, amount, status) VALUES(?,?,?,'processing')"
        " ON DUPLICATE KEY UPDATE status='processing'",
        order_id, uid, amount);
    if (ret != 0) { return ERR_DB; }

    // Step 2: 调用发奖接口
    ret = reward_client.Send(uid, order_id, amount);
    if (ret != 0) {
        LOG_ERROR("SendReward fail uid=%lu order_id=%s ret=%d", uid, order_id.c_str(), ret);
        // 本地状态标记失败，后续可重试
        db.Execute("UPDATE reward_orders SET status='fail' WHERE order_id=?", order_id);
        return ret;
    }

    // Step 3: 本地状态置为 "完成"
    db.Execute("UPDATE reward_orders SET status='done' WHERE order_id=?", order_id);
    return 0;
}

// ✗ 错误：先调发奖，未记录本地状态，失败后无法追踪/重试
int ProcessReward(uint64_t uid, const std::string& order_id, int64_t amount) {
    return reward_client.Send(uid, order_id, amount);
}
```

---

## 4. 存储（DB & Redis）

**检查点：**
- [ ] 是否有删除大 key 的操作（如榜单 key），大 key 删除会堵塞 Redis
- [ ] DB UPDATE 的 WHERE 条件是否足够严谨（状态机转换要带上当前状态条件）
- [ ] 减少余额/扣款的 WHERE 条件必须包含 `余额 > 本次扣减量`
- [ ] 是否对 SQL 注入做了处理（禁止拼接用户输入到 SQL）
- [ ] Redis 数据全球 FOSS 同步，任一大区写操作会异步同步到其他大区（注意跨区数据一致性）
- [ ] 存在 Redis 缓存的数据：先更新 DB，再更新 Redis，各场景保持一致

**风险值：** 高

**解决方案：**
- 大 key 删除使用 `UNLINK`（异步删除）或分批 `HDEL`/`ZREMRANGEBYRANK`
- UPDATE 语句加上状态约束：`WHERE status = 'pending'`
- 扣减操作加余额保护：`WHERE balance >= deduct_amount`
- SQL 使用参数化查询，禁止字符串拼接

**最小示例：**
```cpp
// ✓ 正确：状态机转换带当前状态条件
db.Execute("UPDATE orders SET status='processing' WHERE order_id=? AND status='pending'",
           order_id);

// ✗ 错误：未带当前状态，可能重复更新或并发竞争
db.Execute("UPDATE orders SET status='processing' WHERE order_id=?", order_id);

// ✓ 正确：余额扣减带余额保护
db.Execute("UPDATE wallets SET balance=balance-? WHERE uid=? AND balance>=?",
           amount, uid, amount);

// ✗ 错误：无余额保护，可能扣成负数
db.Execute("UPDATE wallets SET balance=balance-? WHERE uid=?", amount, uid);
```

---

## 5. 可扩展性

**检查点：**
- [ ] Web 请求协议（PSS_ 开头）的 seqId 使用 `uint64_t`，避免 5 秒内 http2yy 收到相同 seqId
- [ ] 持续增长的数值（如经验值、积分）使用 `uint64_t`，不用 `int32_t`
- [ ] 建表整型字段：数值可能超过 1024 的使用 `BIGINT`，不用 `BIGINT(11)` 或 `INT`
- [ ] varchar 字段若后期可能存 JSON（如图像链接），长度用 512 或 1024

**风险值：** 中

**解决方案：**
- 新协议 seqId 字段类型统一为 `uint64_t`
- 经验值、礼物数量等业务字段统一使用 `uint64_t`

**最小示例：**
```cpp
// ✓ 正确
struct UserInfo {
    uint64_t exp;        // 经验值，持续增长
    uint64_t seq_id;     // 请求序列号
};

// ✗ 错误
struct UserInfo {
    int32_t exp;         // 可能溢出
    int32_t seq_id;      // 5秒内可能重复
};
```

---

## 6. 健壮性与高可用

**检查点：**
- [ ] 调用下游是否有降级策略（下游故障时返回可接受的默认值）
- [ ] 非关键链路的下游调用，下游出错时是否正确处理业务影响
- [ ] 服务调用下游要能跨区路由（上游只在 SG，下游因故障只剩 US，也能路由过去）
- [ ] 单点故障的情况下，是否支持业务转移（关键定时任务/服务单点挂掉后，是否有其他节点接管）

**风险值：** 高

**解决方案：**
- 非核心下游调用加超时+降级：超时返回默认值，不阻塞主流程
- 服务注册时配置跨区路由策略

**最小示例：**
```cpp
// ✓ 正确：下游超时降级
UserLevel level = kDefaultLevel;
if (!downstream.GetUserLevel(uid, &level, kTimeoutMs)) {
    LOG_WARN("GetUserLevel timeout, uid=%lu, use default", uid);
    // 使用默认值，继续主流程
}

// ✗ 错误：下游失败直接返回错误，影响主流程
UserLevel level;
if (!downstream.GetUserLevel(uid, &level, kTimeoutMs)) {
    return ERR_DOWNSTREAM;  // 下游抖动导致主业务全部失败
}
```

---

## 7. 编码质量

**检查点：**
- [ ] 分页查询是否有防死循环保护（查询次数上限 + 空结果终止）
- [ ] SQL 语句是否有合适的查询条件和索引
- [ ] 是否存在死锁风险（多锁获取顺序是否一致）
- [ ] 涉及订单的哈希一致处理：灰度机器不能参与处理（哈希路由要考虑灰度隔离）
- [ ] 关键代码是否充分注释（核心逻辑、边界条件、异常处理）

**风险值：** 高

**解决方案：**
- 分页循环必须有 `max_loop` 计数器和空结果 break
- 多锁按固定顺序加锁，避免死锁
- 灰度部署时，基于 uid/orderId 哈希的处理逻辑要排除灰度机器

**最小示例：**
```cpp
// ✓ 正确：分页查询防死循环
const int kMaxLoop = 1000;
int64_t last_id = 0;
for (int loop = 0; loop < kMaxLoop; ++loop) {
    auto rows = db.Query("SELECT * FROM t WHERE id > ? LIMIT ?", last_id, kPageSize);
    if (rows.empty()) break;
    for (auto& row : rows) { Process(row); }
    last_id = rows.back().id;
}

// ✗ 错误：无循环次数限制，数据异常时死循环
int64_t last_id = 0;
while (true) {
    auto rows = db.Query("SELECT * FROM t WHERE id > ? LIMIT ?", last_id, kPageSize);
    if (rows.empty()) break;
    // 若 Process 不更新 last_id，永远不会 break
    for (auto& row : rows) { Process(row); }
}
```

---

## 8. 日志规范

**检查点：**
- [ ] 关键路径日志是否打印 `from` 信息（发起方 sid）
- [ ] 每个请求有唯一标识（如 uid），seqId，所有日志（含异常/错误）尽可能带上该标识
- [ ] 日志是否包含必要字段

**必要字段清单：**

| 字段 | 说明 | 示例 |
|------|------|------|
| `uid` | 用户ID，链路追踪锚点 | `uid=%lu` |
| `from` | 发起方 sid，定位来源 | `from=%s` |
| 核心业务参数 | 业务唯一标识（orderId、gift_id 等） | `order_id=%s` |
| `ret` / `err` | 返回码或错误码 | `ret=%d` |

**风险值：** 中

**解决方案：**
- 所有日志使用流式格式：`LOG(INFO) << "uid:" << uid << ",from:" << from << ",cmd:" << cmd << ",...,ret:" << ret`
- 异常/错误日志必须带 uid，便于通过 uid 检索完整调用链

**最小示例：**
```cpp
// ✓ 正确：必要字段完整，流式日志格式
LOG(INFO) << "ProcessGift uid:" << uid << ",from:" << from
          << ",cmd:" << cmd << ",gift_id:" << gift_id
          << ",cnt:" << gift_cnt << ",ret:" << ret;

// ✗ 错误：缺少 uid/from，无法检索链路
LOG(INFO) << "ProcessGift gift_id:" << gift_id << ",ret:" << ret;
```

---

## 9. 业务安全

**检查点：**
- [ ] 用户输入内容是否做了敏感词过滤（IM 消息、公屏、昵称等场景）
- [ ] 全网 push 消息是否有白名单保护，避免测试内容发到线上

**风险值：** 高

**解决方案：**
- 所有用户输入通过内容安全服务过滤后再处理/存储
- 全网推送接口加 `is_test` 标记 + 白名单保护，上线初期限定测试 uid 列表