# 消息队列与一致性规范

## 1. 顺序与幂等
**检查点：**
- [ ] 是否依赖跨 topic/partition 顺序
- [ ] 是否按 `msg_id/order_id` 幂等去重
**风险值：** 高
**解决方案：**
- 业务不依赖全局顺序，使用状态机或幂等层
- 乱序与重复消费必须有告警
**最小示例：**
```cpp
void OnEvent(const Event& e) { state_machine_.Handle(e); }
```

## 2. 单一数据源
**检查点：**
- [ ] 同一业务状态是否存在多个真值存储
- [ ] 本地缓存是否仅做加速
**风险值：** 高
**解决方案：**
- 明确唯一真值存储
- 缓存失效或冲突时以真值源为准
**最小示例：**
```cpp
// source-of-truth = redis/db, local cache only accelerator
```

## 3. 队列积压治理
**检查点：**
- [ ] 消费延迟/失败率/积压长度是否有监控
- [ ] 是否有分流、扩容、降级预案
**风险值：** 中
**解决方案：**
- 监控到阈值自动告警
- 按优先级拆分消费与限流
**最小示例：**
```cpp
if (lag > kLagThreshold) Alarm("consumer_lag");
```

## 4. Redis 协同规则
**检查点：**
- [ ] 去重 key 是否设置 TTL
- [ ] Lua 是否保持单 key 原子语义
**风险值：** 中
**解决方案：**
- 去重 key 必设 TTL
- 多步操作优先 Lua 原子化
**最小示例：**
```cpp
redis.SetEx("dedup:"+msg_id, 300, "1");
```
