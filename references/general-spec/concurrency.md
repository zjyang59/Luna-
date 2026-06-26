# 并发规范

## 1. 流量突增保护
**检查点：**
- [ ] 活动入口是否有限流与快速失败
- [ ] 是否通过 knowledge-base skill 搜索 common-cpp 库中 freq_limiter 代码使用
**风险值：** 高
**解决方案：**
- 使用前通过 knowledge-base skill 搜索 common-cpp 库中 freq_limiter 获取用法；使用公共库限流并配置分级阈值
- 超限立即返回，避免线程与下游被打满
**最小示例：**
```cpp
#include "live_comm/freq_limiter/rate_limiter.h"
if (!limiter_mgr.tryGetToken("api_name", 1)) return;
```

## 2. 幂等与重试安全
**检查点：**
- [ ] 写操作是否有 `order_id/request_id`
- [ ] 重试是否可能导致重复扣减/发奖
**风险值：** 高
**解决方案：**
- 以业务唯一键做幂等去重
- 重试仅允许在幂等保护下执行
**最小示例：**
```cpp
std::string id = req.order_id().empty() ? GenerateOrderId() : req.order_id();
return reward_service_.SendRewardWithIdempotency(id, req);
```

## 3. 线程池与阻塞
**检查点：**
- [ ] 是否在业务线程 `get()/join()` 阻塞等待
- [ ] 父子任务是否共用同一线程池
**风险值：** 高
**解决方案：**
- 父子任务拆分线程池
- 异步链路优先回调/投递，不做同步阻塞
**最小示例：**
```cpp
// bad: future.get() on request thread
// good: submit + callback
```

## 4. 分布式锁（公共库优先）
**检查点：**
- [ ] 跨进程互斥是否通过 knowledge-base skill 搜索 common-cpp 库中 global_lock 代码使用
- [ ] 锁 key 是否业务唯一且可观测
**风险值：** 高
**解决方案：**
- 使用 `GlobalLock`，设置合理 TTL 与续约间隔
- common-cpp 库中 global_lock 未覆盖时，文档标注原因并评估沉淀
**最小示例：**
```cpp
#include "live_comm/global_lock/global_lock.h"
live_comm::GlobalLock lock("redis_instance", "biz:key", 10);
if (!lock.tryLock()) return;
lock.unLock();
```

## 5. Redis 原子性
**检查点：**
- [ ] 多步改写是否存在竞态
- [ ] `incr/decr` 回滚逻辑是否安全
**风险值：** 高
**解决方案：**
- 多步更新合并为 Lua/事务原子操作
- 避免跨 key 非原子回滚
**最小示例：**
```cpp
// use Lua to ensure atomic update
```

## 6. 批量并发与写合并
**检查点：**
- [ ] 大批量处理是否仍在串行执行
- [ ] 单批是否设置上限并支持分批
- [ ] 同一用户多次写入是否可合并
- [ ] 是否存在批量放大下游压力
**风险值：** 中
**解决方案：**
- 需要实时返回时优先并发执行，超过阈值必须拆批
- 先本地聚合，再一次性下发，避免重复写下游
- 将非核心写入异步化，降低主链路阻塞
**最小示例：**
```cpp
#include "bthread/bthread.h"
// pattern: start_background -> join -> merge
merged[uid] += delta;
```
