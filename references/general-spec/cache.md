# 缓存与 Redis 规范

## 1. Key 设计
**检查点：**
- [ ] 命名是否有业务前缀且简洁
- [ ] 是否避免非法字符（空格、换行、引号）
**风险值：** 中
**解决方案：**
- 统一 `biz:module:key` 风格
- 关键 key 建立命名规范与审查清单
**最小示例：**
```cpp
std::string key = "lottery:result:" + region_code;
```

## 2. 热 key / 大 key
**检查点：**
- [ ] 热 key 是否拆分或本地缓存兜底
- [ ] value/集合是否可能无界增长
**风险值：** 高
**解决方案：**
- 按 uid/区域拆 key，降低单点热点
- 大对象改分片或降维存储
**最小示例：**
```cpp
std::string key = "rank:" + std::to_string(uid % 128);
```

## 3. TTL 与雪崩防护
**检查点：**
- [ ] 缓存 key 是否设置 TTL
- [ ] 是否添加随机过期抖动
**风险值：** 高
**解决方案：**
- 统一 TTL 基线 + 随机抖动
- 回源链路配置限流
**最小示例：**
```cpp
int ttl = base_ttl + (rand() % jitter);
```

## 4. 防穿透与回源
**检查点：**
- [ ] 是否有空值缓存/BloomFilter/参数校验
- [ ] 回源失败是否可观测（日志/指标/告警）
**风险值：** 高
**解决方案：**
- 至少启用一种防穿透策略
- 禁止静默回源
**最小示例：**
```cpp
if (!found) redis.SetEx("miss:"+key, 60, "1");
```

## 5. Redis 命令约束
**检查点：**
- [ ] 是否避免生产禁用命令（`keys` 等）
- [ ] 大 N 场景是否使用 scan 系列命令
**风险值：** 高
**解决方案：**
- 使用 `hscan/sscan/zscan` 代替 O(N) 全量命令
- 大查询必须分段与限流
**最小示例：**
```cpp
// use hscan instead of hgetall on huge hash
```

## 6. 进程内缓存（公共库优先）
**检查点：**
- [ ] 是否通过 knowledge-base skill 搜索 common-cpp 库中 mem_cache 代码使用
- [ ] 是否设置容量上限、TTL、清理参数
**风险值：** 高
**解决方案：**
- 使用前通过 knowledge-base skill 搜索 common-cpp 库中 mem_cache 获取头文件与用法；优先 `MemCache2`/`PingPongMap`，避免重复造轮子
- common-cpp 库中 mem_cache 未覆盖时，文档说明并评估沉淀
**最小示例：**
```cpp
#include "live_comm/mem_cache/mem_cache.h"
live_comm::mem_cache::CacheOpt opt;
opt.m_ttl = 120; opt.m_capacity = 100000; opt.m_random = true;
```
