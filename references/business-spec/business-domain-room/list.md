---
domain: room
subdomain: list
description: 房间列表业务规范，确保列表过滤、排序、推荐、降权逻辑符合产品口径和业务约束
---

# 房间列表业务规范

## 检查项: 列表业务口径与兜底行为
- **描述**: 检查列表构建、过滤、排序和推荐兜底逻辑是否与产品口径、现网流量和客户端预期一致。
- **风险值**: 高
- **规范**:
  - 修改列表过滤、排序、降权和上榜条件时，要先确认产品口径、灰度流量和客户端可见结果是否一致。
  - 下线旧列表逻辑、旧开关或旧 Handler 前，需要核实剩余流量、调用方依赖和回退路径，避免静默影响线上结果。
  - 列表构建阶段裁剪字段、默认值和机审/风控状态时，要保证请求侧和展示侧看到的是同一套业务语义。

## 检查项: 版本号必须正确判断功能可见性
- **描述**: 不同客户端版本支持不同的列表功能和入口，必须根据版本号控制可见性
- **风险值**: 高
- **规范**:
  - 每个功能入口都有最低版本要求（如 VERSION_DATE_ENTRANCE、VERSION_HEAT_ENTRANCE、VERSION_NEW_GIRL_LIST）
  - 版本号检查必须在功能逻辑之前，低版本直接返回 RES_OK
  - 新功能上线时必须定义版本常量，不能使用魔法数字
  - 版本号比较使用 `<` 或 `>=`，不能使用 `==`，避免跳版本问题
  - Lite 版本（轻量版）通常不支持复杂功能，需要单独判断 isLiteVersion
- **示例**:
  ```cpp
  // 正确：版本号检查在前
  if (ctx.clientVersion < VERSION_HEAT_ENTRANCE) {
      return IRoomListGenerator::RES_OK;
  }
  if (ctx.isLiteVersion) {
      return IRoomListGenerator::RES_OK;
  }
  // 执行功能逻辑
  
  // 错误：使用魔法数字
  if (ctx.clientVersion < 12345) { // 不知道这个版本代表什么
      return IRoomListGenerator::RES_OK;
  }
  ```

## 检查项: 去重逻辑必须使用 addedUids 集合
- **描述**: 列表构建过程中，同一房间不能重复出现，必须通过 addedUids 去重
- **风险值**: 高
- **规范**:
  - 每次添加房间到列表前，检查 ctx.addedUids 是否已包含该 uid
  - 添加房间到列表后，立即将 uid 加入 ctx.addedUids
  - 去重检查必须在所有 Generator 中一致执行
  - 入口类房间（IS_ENTRANCE=1）也要加入 addedUids，避免重复
  - 分页拉取时，ignoredUids 参数也要参与去重判断
- **示例**:
  ```cpp
  // 正确：添加前检查，添加后记录
  if (ctx.addedUids.find(info.owner) == ctx.addedUids.end()) {
      roomList.push_back(info);
      ctx.addedUids.insert(info.owner);
  }
  
  // 正确：入口也要去重
  if (getHeatEntrance(ctx, info)) {
      info.reserve["IS_ENTRANCE"] = "1";
      roomList.push_back(info);
      ctx.addedUids.insert(info.owner); // 必须加入
  }
  
  // 错误：未去重直接添加
  roomList.push_back(info); // 可能重复
  ```

## 检查项: 封禁和降权必须正确过滤
- **描述**: 被封禁或降权的主播必须根据封禁类型正确过滤或降权展示
- **风险值**: 高
- **规范**:
  - 封禁类型包括：直播拉黑(ZBLH_DENY_TYPE)、热门降权(BAN_DENY_TYPE)、推荐降权(ANCHOR_DENY_TYPE)、封面降权(COVER_DENY_TYPE)、内容隔离(D/E/F/G/H)、挂机降权(BAN_ON_HOOK)等
  - 每种封禁类型有独立的缓存和查询逻辑，通过 BlackList 单例管理
  - 封禁信息包含 end_time（结束时间）和 ext（扩展信息如 session_id、punish_type）
  - 封禁状态要定时刷新（2秒），过期的封禁要及时清理
- **示例**:
  ```cpp
  // 正确：检查封禁状态
  if (BlackList::getInstance()->isBlack(uid)) {
      // 直播拉黑，完全过滤
      continue;
  }
  if (BlackList::getInstance()->isHotBan(uid)) {
      // 热门降权，降低排序权重
      applyDenyWeight(uid);
  }
  
  // 正确：封禁信息包含时间和扩展
  BanMsg& msg = bannedUid2endTime[uid];
  msg.end_time = binfo.begin_time() + binfo.duration();
  parseBanExt(binfo.ext_info(), msg.ext);
  
  // 错误：未检查封禁直接展示
  roomList.push_back(getRoomInfo(uid)); // 可能展示被封禁主播
  ```

## 检查项: 置顶逻辑必须按优先级和位置插入
- **描述**: 列表中的置顶房间（礼物置顶、SVIP置顶、固定置顶、小时榜置顶等）必须按规则插入指定位置
- **风险值**: 中
- **规范**:
  - 置顶类型包括：礼物置顶(PopularGiftTopListGenerator)、SVIP置顶(PopularSvipBoostTopListGenearator)、固定置顶(PopularFixRecTopListGenerator)、小时榜置顶(HourRankListFixTopListGenerator)等
  - 置顶位置由配置或算法决定，不能随意调整
  - 多个置顶规则按优先级顺序执行，高优先级的先插入
  - 置顶房间也要参与去重，避免重复展示
  - 置顶房间要设置 owner_reason 标识来源（如 kOwnerReasonTypeBanner、kOwnerReasonTypeHeatEntrance）
  - 客户端类型可以禁用特定置顶（isTopForbid）
- **示例**:
  ```cpp
  // 正确：按位置插入置顶
  uint32_t insert_index = bannerIndex - pushedRoomSize;
  std::vector<room_info>::iterator it = roomList.begin();
  for (uint32_t i = 0; i < insert_index && it != roomList.end(); i++) {
      it++;
  }
  info.reserve[room_common::kBroomOwnerReason] = 
      std::to_string(room_common::kOwnerReasonTypeBanner);
  roomList.insert(it, info);
  ctx.addedUids.insert(info.owner);
  
  // 正确：检查客户端类型禁用
  if (ctx.isTopForbid(HomePageTopType::kHeatEntrance)) {
      return IRoomListGenerator::RES_OK;
  }
  
  // 错误：直接追加到末尾
  roomList.push_back(topRoom); // 置顶失效
  ```

## 检查项: 房间类型判断必须使用标准方法
- **描述**: 判断房间类型（普通房、多人房、PK房、语音房等）必须使用 RoomBasicInfo 提供的标准方法
- **风险值**: 中
- **规范**:
  - 使用 isNormalRoom()、isMultiGuestRoom()、isPkRoom()、isVoiceRoom() 等标准方法
  - 不要直接位运算 roomType 或 roomAttr，容易出错
  - PK 类型细分：isOneVOnePk()（1v1）、isTeamPkType()（团战）、isMultiLinePk()（多人）、isMultiRoomPk()（多人房PK）
  - 多人房细分：isMultiGuestVideoRoom()（视频多人房）、isMultiGuestVoiceRoom()（语音多人房）
  - 特殊房间：isDateRoom()（约会房）、isMiniGameRoom()（小游戏房）、isChannelRoom()（频道房）、isThemeRoom()（主题房）
  - 房间状态：isBlackScreenStat()（黑屏）、isCloseCameraNormalRoom()（关摄像头）、isLowQuality()（低质量）
- **示例**:
  ```cpp
  // 正确：使用标准方法
  if (roomInfo.isNormalRoom() && !roomInfo.isMultiGuestRoom()) {
      // 单人普通房逻辑
  }
  if (roomInfo.isPkRoom() && roomInfo.isOneVOnePk()) {
      // 1v1 PK房逻辑
  }
  
  // 错误：直接位运算
  if (roomInfo.roomType & 0x01) { // 不知道这个位代表什么
      // 逻辑
  }
  ```

## 检查项: 推荐列表必须处理异步数据和兜底
- **描述**: 推荐列表依赖算法服务返回的 uid 列表，必须正确处理异步数据和兜底逻辑
- **风险值**: 高
- **规范**:
  - 推荐数据通过 AsyncHotliveListGenerator、AsyncCountryListGenerator 等异步 Generator 获取
  - 异步数据包含 uid、auto_play_score（自动播放分数）、live_room_popup（弹窗标识）、rerank_strategy（重排策略）、rec_res_label（推荐标签）
  - 推荐服务超时或失败时，必须有兜底逻辑（如使用热度排序、国家排序）
  - 推荐错误 uid 数量超过阈值（recommend_error_uid_threshold）时，要告警
  - 推荐数据要透传给客户端，不能丢失算法标签
- **示例**:
  ```cpp
  // 正确：处理推荐数据
  RECOMMEND_GENERATOR_DEFINE(AsyncHotliveListGenerator)
  int32_t AsyncHotliveListGenerator::generateRoomList(
      RoomListRequest::RoomListContex& ctx,
      std::vector<room_info>& roomList) {
      
      if (!m_users || m_users->empty()) {
          // 兜底逻辑：使用热度排序
          return fallbackToHotList(ctx, roomList);
      }
      
      for (const auto& user : *m_users) {
          if (ctx.addedUids.find(user.uid) != ctx.addedUids.end()) {
              continue;
          }
          room_info info = getRoomInfo(user.uid);
          info.reserve["auto_play_score"] = std::to_string(user.auto_play_score);
          info.reserve["rerank_strategy"] = user.rerank_strategy;
          roomList.push_back(info);
          ctx.addedUids.insert(user.uid);
      }
      return IRoomListGenerator::RES_OK;
  }
  
  // 错误：推荐失败直接返回空
  if (!m_users) {
      return IRoomListGenerator::RES_OK; // 用户看到空列表
  }
  ```

## 检查项: 国家和地区过滤必须正确处理
- **描述**: 列表按国家或地区过滤时，必须正确解析和匹配国家码
- **风险值**: 中
- **规范**:
  - 国家码从 user_loc（用户位置 JSON）或 countrycode 字段获取
  - 国家码长度必须为 2（如 "US"、"IN"、"BR"）
  - 特殊国家有特殊处理逻辑（如印度 IN 的封禁逻辑）
  - 国家列表按国家维度聚合数据（buildCountryList）
  - 营收国家码（revenue country code）和活动国家码（activity country code）可能不同
  - 国家码要参与缓存 key 构建（getListKey）
- **示例**:
  ```cpp
  // 正确：解析国家码
  std::string country;
  auto miter = request->reserve().find("user_loc");
  if (miter != request->reserve().end()) {
      country = Utils::getUserCountryCodeByLocJson(fromuid, miter->second);
  }
  if (country.length() != 2) {
      LOG(WARNING) << "invalid country code: " << country;
      return false;
  }
  
  // 正确：按国家聚合
  for (const auto& entry : listEntries) {
      const auto& cc = entry.country;
      auto key = getListKey(DenyList, cc);
      entryMap[key].push_back(entry);
  }
  
  // 错误：未验证国家码
  auto key = getListKey(type, ctx.countrycode); // 可能是空或非法值
  ```

## 检查项: 分页逻辑必须正确处理 fetchNum 和 lastFetchNum
- **描述**: 列表分页拉取时，必须正确处理请求数量和已拉取数量
- **风险值**: 中
- **规范**:
  - toFetchNum 表示本次要拉取的数量
  - lastFetchNum 表示上次已拉取的数量
  - pushedRoomSize 表示已推送给客户端的房间数量
  - 分页时要跳过 ignoredUids（客户端已有的房间）
  - 列表不足时不能返回错误，返回实际数量即可
  - Banner 等入口的插入位置要考虑 pushedRoomSize
- **示例**:
  ```cpp
  // 正确：分页逻辑
  uint32_t selectedSize = 0;
  for (const auto& entry : (*list)) {
      if (ctx.addedUids.find(entry.uid) == ctx.addedUids.end() &&
          ctx.ignoredUids.find(entry.uid) == ctx.ignoredUids.end()) {
          uidlist.push_back(entry);
          selectedSize++;
      }
      if (selectedSize >= ctx.toFetchNum) {
          break;
      }
  }
  
  // 正确：Banner 位置计算
  uint32_t pushedRoomSize = ctx.lastFetchNum;
  if (pushedRoomSize <= bannerIndex) {
      uint32_t insert_index = bannerIndex - pushedRoomSize;
      roomList.insert(roomList.begin() + insert_index, bannerInfo);
  }
  
  // 错误：未考虑已拉取数量
  roomList.insert(roomList.begin() + bannerIndex, bannerInfo); // 位置错误
  ```

## 检查项: 多人房麦位数判断必须根据房间配置
- **描述**: 判断多人房是否满座或半满时，必须根据 roomAttrEx 确定麦位数
- **风险值**: 中
- **规范**:
  - 多人房麦位数由 roomAttrEx 标志位决定：0x01(4人房)、0x02(6人房)、0x04(9人房)、0x100(12人房)
  - 满座判断：4人房>=3、6人房>=5、9人房>=8、12人房>=11（isMultiGuestFullSeated）
  - 半满判断：4人房>=1、6人房>=2、9人房>=4、12人房>=5（isMultiGuestHalfFullSeated）
  - 麦位用户信息从 micInfo JSON 解析，包含 uid、seat、status、micType
  - 麦位数为 0 时，getMicUsers 返回 false
- **示例**:
  ```cpp
  // 正确：根据配置判断
  bool RoomBasicInfo::isMultiGuestFullSeated() const {
      if (roomAttrEx & 0x01) { // 4人房
          return micNum >= 3;
      }
      if (roomAttrEx & 0x02) { // 6人房
          return micNum >= 5;
      }
      if (roomAttrEx & 0x04) { // 9人房
          return micNum >= 8;
      }
      if (roomAttrEx & 0x100) { // 12人房
          return micNum >= 11;
      }
      return false;
  }
  
  // 错误：固定阈值
  if (roomInfo.micNum >= 8) { // 未考虑房间配置
      // 满座逻辑
  }
  ```

