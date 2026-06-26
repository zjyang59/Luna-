---
domain: gift
subdomain: gift_query
description: 礼物查询业务规范，确保查询接口的性能、准确性和安全性
---

# 礼物查询业务规范

## 检查项: 查询参数校验与防刷
- **描述**: 查询接口必须对输入参数进行严格校验，防止恶意查询和资源滥用
- **风险值**: 高
- **规范**:
  - 必须校验用户 ID、礼物 ID 等关键参数的合法性（非零、非负、范围检查）
  - 批量查询接口必须限制单次查询数量上限（建议不超过 100 条）
  - 时间范围查询必须限制最大时间跨度（建议不超过 90 天）
  - 对高频查询用户进行限流保护，防止接口被刷
  - 敏感查询（如用户消费记录）必须验证查询者权限
- **示例**:
  ```cpp
  // 正确：完整的参数校验
  void GiftQueryService::QueryUserGiftHistory(
      const QueryUserGiftHistoryReq& req, QueryUserGiftHistoryRes& res) {

      // 1. 基础参数校验
      if (req.uid == 0) {
          res.set_ret(ERR_INVALID_PARAM);
          res.set_msg("Invalid uid");
          return;
      }

      // 2. 批量查询数量限制
      if (req.gift_ids_size() > 100) {
          res.set_ret(ERR_BATCH_LIMIT_EXCEEDED);
          res.set_msg("Batch query limit exceeded, max 100");
          LOG(WARNING) << "Batch query limit exceeded, uid=" << req.uid()
                       << ", count=" << req.gift_ids_size();
          return;
      }

      // 3. 时间范围校验
      int64_t time_span = req.end_time() - req.start_time();
      if (time_span > 90 * 86400) {
          res.set_ret(ERR_TIME_RANGE_TOO_LARGE);
          res.set_msg("Time range too large, max 90 days");
          return;
      }

      // 4. 权限校验（查询他人记录需要管理员权限）
      if (req.uid() != req.query_uid() && !IsAdmin(req.uid())) {
          res.set_ret(ERR_PERMISSION_DENIED);
          res.set_msg("Permission denied");
          LOG(WARNING) << "Unauthorized query attempt, uid=" << req.uid()
                       << ", target_uid=" << req.query_uid();
          return;
      }

      // 执行查询逻辑
      DoQuery(req, res);
  }

  // 错误：缺少参数校验
  void QueryGiftHistory(const QueryReq& req, QueryRes& res) {
      // 直接查询，可能导致数据库压力过大
      auto results = db->Query("SELECT * FROM gift_history WHERE uid=" +
                               std::to_string(req.uid()));
      // 未限制查询数量和时间范围
  }
  ```

## 检查项: 缓存优先与降级策略
- **描述**: 查询接口必须优先使用缓存，并在缓存失败时有明确的降级策略
- **风险值**: 高
- **规范**:
  - 热点数据（礼物配置、用户等级等）必须优先从缓存读取
  - 缓存未命中时才查询数据库，并将结果写入缓存
  - 缓存查询失败时必须记录日志和监控打点，但不能阻塞业务
  - 对于非关键数据，缓存失败可以返回默认值或空结果
  - 数据库查询失败时，可以返回过期缓存数据（如果可接受）
  - 缓存 TTL 要根据数据更新频率合理设置（配置数据 1 小时，动态数据 5-10 分钟）
- **示例**:
  ```cpp
  // 正确：缓存优先 + 降级策略
  bool GiftQueryService::GetGiftConfig(uint64_t gift_id, GiftConfig& config) {
      // 1. 尝试从缓存读取
      std::string cache_key = "gift:config:" + std::to_string(gift_id);
      std::string cache_data;

      if (redis_client_->Get(cache_key, &cache_data)) {
          if (ParseFromString(cache_data, &config)) {
              GIFT_MONITOR_COUNT("gift_query.cache_hit", 1);
              return true;
          }
      }

      GIFT_MONITOR_COUNT("gift_query.cache_miss", 1);

      // 2. 缓存未命中，查询数据库
      if (!db_client_->QueryGiftConfig(gift_id, &config)) {
          LOG(ERROR) << "Failed to query gift config from DB, gift_id=" << gift_id;
          GIFT_MONITOR_COUNT("gift_query.db_error", 1);

          // 3. 降级策略：返回默认配置
          config = GetDefaultGiftConfig();
          return false;
      }

      // 4. 将查询结果写入缓存
      std::string serialized_data = SerializeToString(config);
      if (!redis_client_->SetEx(cache_key, serialized_data, 3600)) {
          LOG(WARNING) << "Failed to set cache for gift config, gift_id=" << gift_id;
          GIFT_MONITOR_COUNT("gift_query.cache_set_error", 1);
          // 不影响主流程
      }

      return true;
  }

  // 错误：直接查询数据库，未使用缓存
  bool GetGiftConfig(uint64_t gift_id, GiftConfig& config) {
      return db_client_->QueryGiftConfig(gift_id, &config);
      // 每次都查询数据库，性能差
  }
  ```

## 检查项: 批量查询优化
- **描述**: 批量查询接口必须进行性能优化，避免 N+1 查询问题和循环调用
- **风险值**: 中
- **规范**:
  - 批量查询必须使用 IN 查询或批量接口，禁止在循环中逐个查询
  - 批量查询结果要按请求顺序或 ID 顺序返回，方便调用方处理
  - 对于部分查询失败的情况，要明确返回成功和失败的 ID 列表
  - 批量查询缓存时，要使用 MGET 等批量接口，减少网络开销
  - 查询结果为空时，要缓存空结果（设置较短 TTL），防止缓存穿透
- **示例**:
  ```cpp
  // 正确：批量查询优化
  void GiftQueryService::BatchGetGiftInfo(
      const BatchGetGiftInfoReq& req, BatchGetGiftInfoRes& res) {

      std::vector<uint64_t> gift_ids(req.gift_ids().begin(), req.gift_ids().end());

      // 1. 批量查询缓存
      std::vector<std::string> cache_keys;
      for (uint64_t gift_id : gift_ids) {
          cache_keys.push_back("gift:info:" + std::to_string(gift_id));
      }

      std::vector<std::string> cache_values;
      std::vector<uint64_t> cache_miss_ids;

      if (redis_client_->MGet(cache_keys, &cache_values)) {
          for (size_t i = 0; i < cache_values.size(); ++i) {
              if (cache_values[i].empty()) {
                  cache_miss_ids.push_back(gift_ids[i]);
              } else {
                  GiftInfo info;
                  if (ParseFromString(cache_values[i], &info)) {
                      (*res.mutable_gift_infos())[gift_ids[i]] = info;
                  }
              }
          }
      } else {
          cache_miss_ids = gift_ids; // 缓存查询失败，全部查 DB
      }

      // 2. 批量查询数据库（仅查询缓存未命中的）
      if (!cache_miss_ids.empty()) {
          std::map<uint64_t, GiftInfo> db_results;
          if (db_client_->BatchQueryGiftInfo(cache_miss_ids, &db_results)) {
              // 3. 批量写入缓存
              std::map<std::string, std::string> cache_data;
              for (const auto& [gift_id, info] : db_results) {
                  (*res.mutable_gift_infos())[gift_id] = info;
                  std::string key = "gift:info:" + std::to_string(gift_id);
                  cache_data[key] = SerializeToString(info);
              }
              redis_client_->MSet(cache_data, 3600);
          }
      }

      res.set_ret(0);
  }

  // 错误：循环查询，N+1 问题
  void BatchGetGiftInfo(const BatchGetGiftInfoReq& req, BatchGetGiftInfoRes& res) {
      for (uint64_t gift_id : req.gift_ids()) {
          GiftInfo info;
          if (GetGiftInfo(gift_id, &info)) { // 每次都是独立查询
              (*res.mutable_gift_infos())[gift_id] = info;
          }
      }
      // 性能极差，100 个礼物需要 100 次查询
  }
  ```

## 检查项: 查询结果过滤与脱敏
- **描述**: 查询接口返回的数据必须根据调用方权限进行过滤和脱敏
- **风险值**: 高
- **规范**:
  - 敏感字段（用户手机号、真实姓名、详细地址等）必须脱敏或不返回
  - 根据调用方身份（普通用户、主播、管理员）返回不同级别的数据
  - 金额相关字段要统一单位（如统一为分），避免精度丢失
  - 已删除或已下架的礼物要明确标识，不能直接返回空
  - 查询结果要包含必要的元数据（总数、是否还有更多数据等）
- **示例**:
  ```cpp
  // 正确：结果过滤与脱敏
  void GiftQueryService::GetUserProfile(
      const GetUserProfileReq& req, GetUserProfileRes& res) {

      UserProfile profile;
      if (!db_client_->QueryUserProfile(req.target_uid(), &profile)) {
          res.set_ret(ERR_USER_NOT_FOUND);
          return;
      }

      // 根据调用者权限返回不同数据
      auto* res_profile = res.mutable_profile();
      res_profile->set_uid(profile.uid());
      res_profile->set_nickname(profile.nickname());
      res_profile->set_avatar(profile.avatar());

      // 敏感信息脱敏
      if (req.uid() == req.target_uid() || IsAdmin(req.uid())) {
          // 本人或管理员可以看到完整信息
          res_profile->set_phone(profile.phone());
          res_profile->set_email(profile.email());
          res_profile->set_balance(profile.balance()); // 单位：分
      } else {
          // 其他人只能看到脱敏信息
          res_profile->set_phone(MaskPhone(profile.phone())); // 138****5678
          res_profile->set_email(MaskEmail(profile.email())); // a***@example.com
          // 余额不返回
      }

      res.set_ret(0);
  }

  // 错误：未脱敏，直接返回所有数据
  void GetUserProfile(const GetUserProfileReq& req, GetUserProfileRes& res) {
      UserProfile profile;
      db_client_->QueryUserProfile(req.target_uid(), &profile);
      *res.mutable_profile() = profile; // 泄露敏感信息
  }
  ```

## 检查项: 分页查询规范
- **描述**: 分页查询接口必须正确处理分页参数，防止深分页性能问题
- **风险值**: 中
- **规范**:
  - 分页参数必须有合理的默认值和上限（page_size 默认 20，最大 100）
  - 禁止使用 OFFSET 进行深分页（offset > 10000），应使用游标分页
  - 返回结果要包含分页元数据（total_count、has_more、next_cursor 等）
  - 对于实时性要求不高的列表，可以缓存首页数据
  - 分页查询要有稳定的排序字段（如 ID、创建时间），避免数据重复或遗漏
- **示例**:
  ```cpp
  // 正确：游标分页
  void GiftQueryService::QueryGiftHistoryWithCursor(
      const QueryGiftHistoryReq& req, QueryGiftHistoryRes& res) {

      // 1. 参数校验与默认值
      int32_t page_size = req.page_size() > 0 ? req.page_size() : 20;
      if (page_size > 100) {
          page_size = 100; // 限制最大值
      }

      uint64_t cursor = req.cursor(); // 上次查询的最后一条记录 ID

      // 2. 使用游标分页（WHERE id > cursor）
      std::string sql = "SELECT * FROM gift_history WHERE uid = ? AND id > ? "
                        "ORDER BY id ASC LIMIT ?";

      std::vector<GiftHistory> results;
      if (!db_client_->Query(sql, req.uid(), cursor, page_size + 1, &results)) {
          res.set_ret(ERR_DB_ERROR);
          return;
      }

      // 3. 判断是否还有更多数据
      bool has_more = results.size() > page_size;
      if (has_more) {
          results.pop_back(); // 移除多查的一条
      }

      // 4. 设置返回结果
      for (const auto& history : results) {
          *res.add_histories() = history;
      }

      res.set_has_more(has_more);
      if (!results.empty()) {
          res.set_next_cursor(results.back().id()); // 下次查询的起点
      }

      res.set_ret(0);
  }

  // 错误：使用 OFFSET 深分页
  void QueryGiftHistory(const QueryGiftHistoryReq& req, QueryGiftHistoryRes& res) {
      int32_t page = req.page();
      int32_t page_size = req.page_size();
      int32_t offset = page * page_size; // 当 page=1000 时，offset=20000

      // 深分页性能极差
      std::string sql = "SELECT * FROM gift_history WHERE uid = ? "
                        "ORDER BY id DESC LIMIT ? OFFSET ?";
      db_client_->Query(sql, req.uid(), page_size, offset, res.mutable_histories());
  }
  ```
