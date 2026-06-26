---
domain: gift
subdomain: gift_coupons
description: 礼物优惠券业务规范，确保折扣计算准确、券使用安全、库存控制合理
---

# 礼物优惠券业务规范

## 检查项: 折扣金额计算必须防止超刷
- **描述**: 折扣金额计算必须严格校验，防止折扣金额超过礼物原价或超过折扣封顶金额
- **风险值**: 高
- **规范**:
  - 折扣金额不能超过礼物原价（`off_num <= gift_price`）
  - 折扣金额不能超过折扣封顶金额（`off_num <= discount_cap`）
  - 礼物价格低于折扣门槛时，折扣金额为 0
  - 折扣率必须在 0-100 范围内，超出范围返回 0
  - 折扣计算结果要向上取整（对用户有利），避免精度丢失
- **示例**:
  ```cpp
  // 正确：完整的折扣金额计算
  uint32_t GetOffNum(const std::shared_ptr<const GiftCouponsInfo>& coupon_info,
                     uint32_t gift_price) {
      // 1. 礼物价格为 0，返回 0
      if (gift_price == 0) {
          return 0;
      }

      // 2. 检查折扣门槛
      if (gift_price < coupon_info->discount_threshold()) {
          return 0;
      }

      uint32_t off_num = 0;
      switch (coupon_info->type()) {
          case GiftCouponsType::GiftCouponsType_Amount: {
              // 固定金额折扣：折扣金额不能超过礼物价格
              off_num = std::min(coupon_info->discount_amount(), gift_price);
              break;
          }
          case GiftCouponsType::GiftCouponsType_Rate: {
              // 百分比折扣：折扣率范围 0-100
              uint32_t discount_rate = coupon_info->discount_rate();
              if (discount_rate > MAX_DISCOUNT_RATE) {
                  break;
              }
              // 折扣金额 = (原价 * 折扣率 / 100) 向上取整
              off_num = std::ceil(static_cast<double>(gift_price) * discount_rate / MAX_DISCOUNT_RATE);
              break;
          }
          default: {
              // 普通折扣券：折扣金额 = 原价 - 折扣价
              uint32_t discount_price = coupon_info->discount_price();
              if (discount_price >= gift_price) {
                  break;
              }
              off_num = gift_price - discount_price;
              break;
          }
      }

      // 3. 折扣金额不能超过折扣封顶金额
      if (coupon_info->discount_cap() > 0 && off_num > coupon_info->discount_cap()) {
          off_num = coupon_info->discount_cap();
      }

      LOG(INFO) << "off_num:" << off_num
          << ", gift_price:" << gift_price
          << ", coupon_info_type:" << coupon_info->type()
          << ", discount_price:" << coupon_info->discount_price()
          << ", discount_cap:" << coupon_info->discount_cap()
          << ", discount_amount:" << coupon_info->discount_amount()
          << ", discount_rate:" << coupon_info->discount_rate()
          << ", discount_threshold:" << coupon_info->discount_threshold();

      return off_num;
  }

  // 错误：未校验折扣金额上限
  uint32_t GetOffNum(uint32_t gift_price, uint32_t discount_rate) {
      return gift_price * discount_rate / 100; // 可能超过礼物价格
  }
  ```

## 检查项: 优惠券参数校验必须完整
- **描述**: 新增或编辑优惠券时，必须对所有参数进行完整校验，防止非法配置
- **风险值**: 高
- **规范**:
  - 优惠券名称不能为空
  - 优惠券状态必须是合法枚举值（STATUS_ON、STATUS_OFF）
  - 优惠券类型必须是合法枚举值（Normal、Free、Group、Amount、Rate、Gift）
  - 折扣价格不能为负数，且不能大于等于礼物原价
  - 折扣率必须在 0-100 范围内
  - 折扣门槛必须大于 0
  - 折扣封顶金额必须大于 0（如果设置）
  - 有效期结束时间必须大于开始时间
- **示例**:
  ```cpp
  // 正确：完整的参数校验
  bool AddAndEditGiftCouponsArgCheck(
      uint32_t seqid, GiftCouponsInfo& info, string& msg) {

      // 1. 名称校验
      if (info.name().size() == 0) {
          msg = "name_empty";
          return false;
      }

      // 2. 状态校验
      if (info.status() != STATUS_ON && info.status() != STATUS_OFF) {
          msg = "status_err";
          return false;
      }

      // 3. 类型校验
      const static std::unordered_set<uint32_t> types = {
          GiftCouponsType_Normal,
          GiftCouponsType_Free,
          GiftCouponsType_Group,
          GiftCouponsType_Amount,
          GiftCouponsType_Rate,
          GiftCouponsType_Gift
      };
      if (types.count(info.type()) == 0) {
          msg = "type_err";
          return false;
      }

      // 4. 折扣价格校验
      if (info.discount_price() < 0) {
          msg = "discount_price_negative";
          return false;
      }

      // 5. 折扣率校验
      if (info.type() == GiftCouponsType_Rate) {
          if (info.discount_rate() == 0 || info.discount_rate() > MAX_DISCOUNT_RATE) {
              msg = "discount_rate_invalid";
              return false;
          }
      }

      // 6. 折扣门槛校验
      if (info.discount_threshold() < 0) {
          msg = "discount_threshold_negative";
          return false;
      }

      // 7. 折扣封顶金额校验
      if (info.discount_cap() < 0) {
          msg = "discount_cap_negative";
          return false;
      }

      // 8. 有效期校验
      if (info.end_time() > 0 && info.begin_time() > 0) {
          if (info.end_time() <= info.begin_time()) {
              msg = "end_time_before_begin_time";
              return false;
          }
      }

      return true;
  }

  // 错误：未校验参数合法性
  bool AddGiftCoupons(const GiftCouponsInfo& info) {
      return InsertCouponsIntoDB(info); // 可能插入非法数据
  }
  ```

## 检查项: 优惠券使用必须校验有效期和库存
- **描述**: 使用优惠券前必须校验有效期、库存、使用次数等限制条件
- **风险值**: 高
- **规范**:
  - 必须校验优惠券是否在有效期内（`begin_time <= now <= end_time`）
  - 必须校验优惠券库存是否充足（`stock > 0` 或 `stock == -1` 表示无限库存）
  - 必须校验用户使用次数是否超限（`use_count < max_use_count`）
  - 必须校验优惠券状态是否为启用状态（`status == STATUS_ON`）
  - 必须校验礼物 ID 是否匹配（如果优惠券绑定了特定礼物）
  - 校验失败时要返回明确的错误码，便于前端提示用户
- **示例**:
  ```cpp
  // 正确：完整的优惠券使用校验
  bool ValidateCouponUsage(
      const GiftCouponsInfo& coupon, uint64_t uid,
      uint64_t gift_id, uint32_t now, string& error_msg) {

      // 1. 状态校验
      if (coupon.status() != STATUS_ON) {
          error_msg = "coupon_disabled";
          return false;
      }

      // 2. 有效期校验
      if (coupon.begin_time() > 0 && now < coupon.begin_time()) {
          error_msg = "coupon_not_started";
          return false;
      }
      if (coupon.end_time() > 0 && now > coupon.end_time()) {
          error_msg = "coupon_expired";
          return false;
      }

      // 3. 库存校验（-1 表示无限库存）
      if (coupon.stock() != -1 && coupon.stock() <= 0) {
          error_msg = "coupon_out_of_stock";
          return false;
      }

      // 4. 用户使用次数校验
      uint32_t user_use_count = GetUserCouponUseCount(uid, coupon.coupon_id());
      if (coupon.max_use_count() > 0 && user_use_count >= coupon.max_use_count()) {
          error_msg = "coupon_use_limit_exceeded";
          return false;
      }

      // 5. 礼物 ID 校验（如果优惠券绑定了特定礼物）
      if (coupon.giftid() > 0 && coupon.giftid() != gift_id) {
          error_msg = "coupon_gift_mismatch";
          return false;
      }

      return true;
  }

  // 错误：未校验有效期和库存
  bool UseCoupon(uint64_t coupon_id, uint64_t uid) {
      DeductCouponStock(coupon_id); // 可能使用过期或无库存的优惠券
      return true;
  }
  ```

## 检查项: 优惠券库存扣减必须原子操作
- **描述**: 优惠券库存扣减必须使用数据库事务或 Redis 原子操作，防止超卖
- **风险值**: 高
- **规范**:
  - 使用数据库事务确保库存扣减和使用记录插入的原子性
  - 使用 Redis DECR 或 Lua 脚本实现库存扣减的原子性
  - 库存扣减失败时要回滚整个操作，不能部分成功
  - 库存扣减前要再次校验库存是否充足（防止并发问题）
  - 库存扣减后要记录使用日志，便于对账和审计
- **示例**:
  ```cpp
  // 正确：使用事务确保库存扣减原子性
  bool UseGiftCoupon(uint64_t coupon_id, uint64_t uid, uint64_t gift_id) {
      // 1. 开启事务
      auto transaction = db_client->BeginTransaction();

      // 2. 锁定优惠券记录（FOR UPDATE）
      GiftCouponsInfo coupon;
      if (!transaction->SelectCouponForUpdate(coupon_id, &coupon)) {
          transaction->Rollback();
          LOG(ERROR) << "Failed to lock coupon, coupon_id:" << coupon_id;
          return false;
      }

      // 3. 再次校验库存
      if (coupon.stock() != -1 && coupon.stock() <= 0) {
          transaction->Rollback();
          LOG(WARNING) << "Coupon out of stock, coupon_id:" << coupon_id;
          return false;
      }

      // 4. 扣减库存
      if (coupon.stock() != -1) {
          if (!transaction->DecrCouponStock(coupon_id, 1)) {
              transaction->Rollback();
              LOG(ERROR) << "Failed to decr stock, coupon_id:" << coupon_id;
              return false;
          }
      }

      // 5. 插入使用记录
      if (!transaction->InsertCouponUseLog(coupon_id, uid, gift_id)) {
          transaction->Rollback();
          LOG(ERROR) << "Failed to insert use log, coupon_id:" << coupon_id;
          return false;
      }

      // 6. 提交事务
      if (!transaction->Commit()) {
          LOG(ERROR) << "Failed to commit transaction, coupon_id:" << coupon_id;
          return false;
      }

      return true;
  }

  // 错误：未使用事务，可能导致超卖
  bool UseGiftCoupon(uint64_t coupon_id, uint64_t uid) {
      DecrCouponStock(coupon_id); // 非原子操作
      InsertCouponUseLog(coupon_id, uid); // 可能失败，但库存已扣减
      return true;
  }
  ```

## 检查项: 优惠券数据定期加载到内存
- **描述**: 优惠券配置数据要定期从数据库加载到内存，并构建多维度索引，提升查询性能
- **风险值**: 中
- **规范**:
  - 使用定时器定期加载优惠券数据（如每 10 秒）
  - 构建多维度索引：按优惠券 ID、按礼物 ID、按礼物 ID + 类型
  - 使用读写锁保护内存数据，读多写少场景性能更好
  - 加载失败时保留旧数据，不能导致服务不可用
  - 记录加载成功的数据量和索引大小，便于监控
- **示例**:
  ```cpp
  // 正确：定期加载优惠券数据并构建索引
  bool GiftCouponsOperatorHelper::OnTimer() {
      uint32_t seqid = GenSeqid();
      LOG(INFO) << "timer load data, seqid:" << seqid;

      // 1. 加载所有优惠券数据
      std::vector<std::shared_ptr<GiftCouponsInfo>> coupons_info;
      if (!DAO_HELPER().LoadAllCoupons(coupons_info)) {
          LOG(ERROR) << "Failed to load coupons, seqid:" << seqid;
          return false; // 保留旧数据
      }

      // 2. 构建索引
      std::vector<std::shared_ptr<const GiftCouponsInfo>> all_gift_coupons_list;
      all_gift_coupons_list.reserve(coupons_info.size());

      // 按优惠券 ID 索引
      std::unordered_map<uint32_t, std::shared_ptr<const GiftCouponsInfo>> coupons_info_index;

      // 按礼物 ID 索引
      std::unordered_map<uint64_t, std::vector<std::shared_ptr<const GiftCouponsInfo>>> coupons_info_giftid_index;

      // 按礼物 ID + 类型索引
      std::unordered_map<uint32_t, std::unordered_map<uint32_t, std::vector<std::shared_ptr<const GiftCouponsInfo>>>> coupons_giftid_type2list_index;

      for (const auto& info : coupons_info) {
          all_gift_coupons_list.emplace_back(info);
          coupons_info_index.emplace(info->coupon_id(), info);
          coupons_info_giftid_index[info->giftid()].emplace_back(info);
          coupons_giftid_type2list_index[info->giftid()][info->type()].emplace_back(info);
      }

      // 3. 排序：按折扣券 ID 升序
      std::sort(all_gift_coupons_list.begin(), all_gift_coupons_list.end(),
          [](const std::shared_ptr<const GiftCouponsInfo>& a,
             const std::shared_ptr<const GiftCouponsInfo>& b) {
              return a->coupon_id() < b->coupon_id();
          });

      // 4. 原子替换内存数据（使用写锁）
      {
          brpc_wlock_guard scoped_lock(&m_coupons_rwlock);
          m_all_gift_coupons_list = std::move(all_gift_coupons_list);
          m_coupons_index = std::move(coupons_info_index);
          m_coupons_giftid_index = std::move(coupons_info_giftid_index);
          m_coupons_giftid_type2list_index = std::move(coupons_giftid_type2list_index);
      }

      // 5. 记录加载结果
      LOG(INFO) << "Coupons loaded, seqid:" << seqid
          << ", total:" << m_all_gift_coupons_list.size()
          << ", index_size:" << m_coupons_index.size()
          << ", giftid_index_size:" << m_coupons_giftid_index.size();

      return true;
  }

  // 查询时使用读锁
  bool GetInfoByCouponIdCache(
      uint64_t coupon_id, std::shared_ptr<const GiftCouponsInfo>& info) {
      brpc_rlock_guard scoped_lock(&m_coupons_rwlock);
      auto iter = m_coupons_index.find(coupon_id);
      if (iter == m_coupons_index.end()) {
          return false;
      }
      info = iter->second;
      return true;
  }

  // 错误：每次查询都访问数据库
  bool GetCouponInfo(uint64_t coupon_id, GiftCouponsInfo& info) {
      return db_client->QueryCoupon(coupon_id, &info); // 性能差
  }
  ```
