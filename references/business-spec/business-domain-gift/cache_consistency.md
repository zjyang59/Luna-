---
domain: gift
subdomain: cache_consistency
description: 礼物业务缓存一致性规范，确保缓存与数据库数据同步，避免脏数据和业务异常
---

# 礼物业务缓存一致性规范

## 检查项: 缓存更新必须与数据变更同步
- **描述**: 所有涉及数据变更的操作（增删改）必须同步更新或删除相关缓存，避免缓存与数据库不一致
- **风险值**: 高
- **规范**:
  - 数据变更操作（UseGiftCoupons、ReturnGiftCoupons、AddGiftCoupons 等）必须删除或更新相关缓存 key
  - 缓存删除失败时必须记录日志并告警，不能静默失败
  - 对于复杂业务对象，需要识别所有相关的缓存 key（用户维度、礼物维度、活动维度等）
  - 缓存删除要在数据库操作成功后立即执行，避免时间窗口内的不一致
  - 跨服务的数据变更需要通知相关服务清理缓存（如通过 repair 接口）
- **示例**:
  ```cpp
  // 正确：数据变更后删除相关缓存
  void GiftCouponsOperatorHelper::UseGiftCouponsByGiftId(
      const UseGiftCouponsByGiftIdReq& req, UseGiftCouponsByGiftIdRes& res) {

      // 1. 执行数据库操作
      if (!UpdateCouponsInDB(req)) {
          LOG(ERROR) << "Failed to update coupons in DB";
          return;
      }

      // 2. 删除用户维度缓存
      std::string user_key = GetUserCouponsKey(req.uid);
      if (!redis_client->Del(user_key)) {
          LOG(ERROR) << "Failed to delete user cache key: " << user_key;
          GIFT_COMMON_ALARM(giftpay_alarm_type::kRedisErr,
                           "delete_user_coupons_cache_failed", user_key);
      }

      // 3. 删除礼物维度缓存
      std::string gift_key = GetGiftCouponsKey(req.gift_id);
      if (!redis_client->Del(gift_key)) {
          LOG(ERROR) << "Failed to delete gift cache key: " << gift_key;
          GIFT_COMMON_ALARM(giftpay_alarm_type::kRedisErr,
                           "delete_gift_coupons_cache_failed", gift_key);
      }
  }

  // 错误：只更新数据库，未删除缓存
  void UseGiftCoupons(const UseGiftCouponsReq& req) {
      UpdateCouponsInDB(req); // 缓存中仍是旧数据
  }
  ```

## 检查项: 跨服务缓存同步机制
- **描述**: 当数据变更影响多个服务时，必须通过统一的缓存清理机制通知所有相关服务
- **风险值**: 高
- **规范**:
  - 使用 repair 接口或消息队列通知其他服务清理缓存
  - 缓存清理接口必须支持批量操作，避免频繁调用
  - 关键业务数据（用户贡献值、礼物库存等）的缓存清理必须有重试机制
  - 缓存清理失败时要记录到监控系统，支持人工介入
  - 新增数据变更接口时，必须在 repair 服务中同步添加缓存清理逻辑
- **示例**:
  ```cpp
  // 正确：通过 repair 接口清理其他服务的缓存
  bool GiftLogistics::AddUserToAnchorContribution(
      uint64_t seqid, uint64_t from_uid, uint64_t to_uid, uint64_t value) {

      // 1. 更新本服务数据
      if (!UpdateContributionInDB(from_uid, to_uid, value)) {
          return false;
      }

      // 2. 清理本服务缓存
      std::string local_key = GetContributionKey(from_uid, to_uid);
      redis_client->Del(local_key);

      // 3. 通知 repair 服务清理其他服务的缓存
      RepairCacheReq repair_req;
      repair_req.set_cache_type(CACHE_TYPE_USER_CONTRIBUTION);
      repair_req.set_from_uid(from_uid);
      repair_req.set_to_uid(to_uid);

      if (!CallRepairService(repair_req)) {
          LOG(ERROR) << "Failed to call repair service for cache cleanup";
          GIFT_COMMON_ALARM(giftpay_alarm_type::kRepairErr,
                           "repair_cache_cleanup_failed",
                           "from_uid:" + std::to_string(from_uid));
          // 不阻塞主流程，但记录告警
      }

      return true;
  }

  // 错误：只清理本服务缓存，未通知其他服务
  bool AddUserContribution(uint64_t from_uid, uint64_t to_uid, uint64_t value) {
      UpdateContributionInDB(from_uid, to_uid, value);
      redis_client->Del(GetContributionKey(from_uid, to_uid));
      return true; // 其他服务仍使用旧缓存
  }
  ```

## 检查项: 缓存 Key 设计规范
- **描述**: 缓存 key 必须具有明确的业务语义和合理的过期时间，避免缓存污染和内存泄漏
- **风险值**: 中
- **规范**:
  - 缓存 key 命名要包含业务前缀、数据类型、唯一标识（如 `gift:coupons:user:{uid}`）
  - 所有缓存必须设置合理的过期时间（TTL），避免永久缓存
  - 对于频繁变更的数据，使用较短的 TTL（如 5-10 分钟）
  - 对于相对稳定的配置数据，可以使用较长的 TTL（如 1 小时）
  - 缓存 key 的设计要考虑清理的便利性，支持按前缀批量删除
- **示例**:
  ```cpp
  // 正确：规范的缓存 key 设计
  class CacheKeyBuilder {
  public:
      // 用户优惠券列表缓存，5 分钟过期
      static std::string GetUserCouponsKey(uint64_t uid) {
          return "gift:coupons:user:" + std::to_string(uid);
      }
      static constexpr int USER_COUPONS_TTL = 300; // 5 分钟

      // 礼物配置缓存，1 小时过期
      static std::string GetGiftConfigKey(uint64_t gift_id) {
          return "gift:config:gift:" + std::to_string(gift_id);
      }
      static constexpr int GIFT_CONFIG_TTL = 3600; // 1 小时
  };

  // 设置缓存时指定 TTL
  void SetUserCouponsCache(uint64_t uid, const std::string& data) {
      std::string key = CacheKeyBuilder::GetUserCouponsKey(uid);
      redis_client->SetEx(key, data, CacheKeyBuilder::USER_COUPONS_TTL);
  }

  // 错误：缓存 key 无业务语义，且未设置过期时间
  void SetCache(uint64_t uid, const std::string& data) {
      std::string key = std::to_string(uid); // key 含义不明确
      redis_client->Set(key, data); // 永久缓存，可能导致内存泄漏
  }
  ```
