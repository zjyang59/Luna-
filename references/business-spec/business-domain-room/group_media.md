---
domain: room
subdomain: group_media
description: 房间媒体服务业务规范，确保进房流程完整、房间状态一致且数据推送准确
---

# 房间媒体服务业务规范

## 检查项: 主播与观众进房检查必须区分
- **描述**: 主播和观众进房有不同的检查流程和权限，必须明确区分并正确处理
- **风险值**: 高
- **规范**:
  - 通过 reserver 字段的 OWNER_RESERVE 和 AUDIENT_RESERVE 标志位区分主播和观众
  - 主播进房调用 checkOwnerJoin，观众进房有独立的检查逻辑
  - 主播进房失败要明确返回错误码，不能静默失败
  - 观众进房时要检查主播是否在房间（bownerInRoom 字段）
  - 标志位校验失败要打点上报（kWJoinMediaOwnerFlagError、kWJoinMediaUserFlagError）
- **示例**:
  ```cpp
  // 正确：区分主播和观众
  if (fromUid == owner) {
      if (pMsg->reserver & PUserJoinMediaGroup::OWNER_RESERVE) {
          isOwnerJoin = true;
      }
  }
  if (isOwnerJoin) {
      joinRes.resCode = checkOwnerJoin(fromUid, uuid, info, pMsg,
                                      checkRescode, resCodeDetail);
      joinRes.flag |= PUserJoinMediaGroupRes::IS_OWNER_FLAG;
  } else {
      // 观众进房逻辑
  }

  // 错误：未区分主播和观众
  joinRes.resCode = checkJoin(fromUid, info, pMsg); // 统一处理
  ```

## 检查项: 房间类型标志位必须正确设置和传递
- **描述**: 房间类型通过多个标志位组合表示，必须正确设置并传递给客户端和下游服务
- **风险值**: 高
- **规范**:
  - 请求中的 reserver 字段和响应中的 flag 字段要对应设置
  - 支持的房间类型：密码房、私密房、语音房、手游房、多人房、HQ 房等
  - 每种房间类型有独立的标志位（SECRET_ROOM_RESERVE、PASSWORD_ROOM_RESERVE 等）
  - 标志位设置后要同步更新 roomType 字段
  - 特殊房间类型（如私密房）要处理密钥生成和传递
- **示例**:
  ```cpp
  // 正确：标志位对应设置
  if (pMsg->reserver & PUserJoinMediaGroup::SECRET_ROOM_RESERVE) {
      joinRes.flag |= PUserJoinMediaGroupRes::SECRET_ROOM_FLAG;
      roomType |= SECRET_LIVE_ROOM_TYPE;
      if ((pMsg->reserver & PUserJoinMediaGroup::FIRST_JOIN_RESERVE && !joinIsPing) ||
          info->getSecretKey() == 0) {
          GroupLogic::procEnterSecretRoom(info);
      }
  }

  // 错误：标志位不对应
  if (pMsg->reserver & PUserJoinMediaGroup::SECRET_ROOM_RESERVE) {
      roomType |= SECRET_LIVE_ROOM_TYPE; // 未设置 flag
  }
  ```

## 检查项: 家族永续房自动开播逻辑
- **描述**: 家族永续房在观众进入时要自动开播，需要检查主播封禁状态和家族信息
- **风险值**: 中
- **规范**:
  - 只有家族永续房且主播不在房间时才触发自动开播
  - 必须先检查主播是否被封禁（BAN->isOwnerForbiddened）
  - 调用 BrpcClient::NotifyFamilyRoomJoin 获取家族信息
  - 设置家族锁、家族 ID、长老 UID 等信息
  - 根据 media_type 设置房间类型（音频或视频）
  - 自动开播失败要返回明确的错误码
- **示例**:
  ```cpp
  // 正确：家族永续房自动开播
  if (!info->isOwnerInRoom() && !info->isPersistRoom() &&
      room_common::isFamilyRoom(pMsg->gid)) {
      if (BAN->isOwnerForbiddened(pMsg->gid, owner)) {
          LOG(WARNING) << "room is banned, gid " << pMsg->gid;
          joinRes.resCode = RES_EPERM;
          resCodeDetail = room_common::ResDetail::kOwnerBanned;
          break;
      }
      broom_family_room::FamilyRoomInfo finfo;
      if (!room_common::BrpcClient::NotifyFamilyRoomJoin(pMsg->gid, finfo)) {
          LOG(ERROR) << "Failed to notify family join";
          joinRes.resCode = RES_ENONEXIST;
          break;
      }
      info->setFamilyLock(finfo.lock());
      info->setFamilyId(finfo.family_id());
      // 设置房间类型...
  }

  // 错误：未检查封禁状态
  if (room_common::isFamilyRoom(pMsg->gid)) {
      NotifyFamilyRoomJoin(pMsg->gid, finfo); // 直接开播
  }
  ```

## 检查项: GA 重启触发的 join 要特殊处理
- **描述**: GA 重启触发的 join 请求（isPing=1）不应该重置某些状态
- **风险值**: 中
- **规范**:
  - 通过 other["isPing"] == "1" 识别 GA 重启触发的 join
  - GA 重启时不重置私密房密钥
  - GA 重启时不清除接管目标信息
  - GA 重启时不触发首次进房的特殊逻辑
  - 判断条件：pMsg->reserver & FIRST_JOIN_RESERVE && !joinIsPing
- **示例**:
  ```cpp
  // 正确：GA 重启时不重置密钥
  bool joinIsPing = false;
  auto pingIter = pMsg->other.find("isPing");
  if (pingIter != pMsg->other.end() && pingIter->second == "1") {
      joinIsPing = true;
  }
  if ((pMsg->reserver & PUserJoinMediaGroup::FIRST_JOIN_RESERVE && !joinIsPing) ||
      info->getSecretKey() == 0) {
      GroupLogic::procEnterSecretRoom(info);
  }

  // 错误：未判断 isPing
  if (pMsg->reserver & PUserJoinMediaGroup::FIRST_JOIN_RESERVE) {
      GroupLogic::procEnterSecretRoom(info); // GA 重启也会重置
  }
  ```

## 检查项: 房间状态更新必须加锁保护
- **描述**: GroupInfo 的状态更新涉及多线程访问，必须正确加锁保护
- **风险值**: 高
- **规范**:
  - 读取房间信息时使用 m_channelsMutex 保护
  - 初始化房间时要在锁内完成
  - 房间状态更新（成员、禁言、黑名单）要加锁
  - 定时器访问房间列表要使用独立的锁（m_timerChannelsMutex）
  - 避免在锁内进行耗时操作（如数据库查询）
- **示例**:
  ```cpp
  // 正确：加锁保护
  boost::shared_ptr<GroupInfo> pCh;
  {
      std::lock_guard<bthread_mutex_t> mutex(m_channelsMutex);
      sid2Group_t::iterator it = m_channels.find(gid);
      if (it != m_channels.end()) {
          pCh = it->second;
      }
  }

  // 错误：未加锁
  sid2Group_t::iterator it = m_channels.find(gid); // 多线程不安全
  if (it != m_channels.end()) {
      pCh = it->second;
  }
  ```

## 检查项: 黑名单加载与同步
- **描述**: 房间初始化时要加载主播的黑名单，并在黑名单变更时同步更新
- **风险值**: 中
- **规范**:
  - 房间初始化时调用 LiveBlackListGw::batchGetBlackList 加载黑名单
  - 黑名单数量受配置限制（blacklistMaxNum、blacklistMaxLoop）
  - 黑名单变更时通过 PSS_BlackListChangeNotify 通知
  - 黑名单要存储在 GroupInfo 中，用于进房和发言检查
  - 黑名单加载失败不应阻塞房间初始化
- **示例**:
  ```cpp
  // 正确：加载黑名单
  std::set<uint32_t> blackUids;
  uint32_t blacklistMaxNum = MySvrConfig::GetInstance()->getBlacklistMaxNum();
  uint32_t maxLoop = MySvrConfig::GetInstance()->getBlacklistMaxLoop();
  room_common::LiveBlackListGw::batchGetBlackList(blacklistMaxNum, maxLoop,
                                                  data.owner, blackUids);
  pCh = initChannel(data, blackUids);

  // 错误：未加载黑名单
  pCh = initChannel(data, {}); // 黑名单为空
  ```

## 检查项: 定时推送数据必须完整且准确
- **描述**: 定时推送房间数据到 linkd 和其他服务，数据必须完整且准确
- **风险值**: 高
- **规范**:
  - 推送数据要包含房间基本信息、成员列表、状态变更等
  - 推送间隔由配置控制（push_viewer_status_time、push_user_count_time）
  - 推送失败要打点上报，但不能阻塞定时器
  - 大房间（人数超过阈值）要限制推送的成员数量
  - 推送数据要携带版本号，支持增量更新
  - 推送逻辑不能有同步brpc调用
- **示例**:
  ```cpp
  // 正确：限制推送成员数量
  static const uint32_t MAX_MEMBER_PUSH_CNT = 2000;
  if (members.size() > MAX_MEMBER_PUSH_CNT) {
      // 只推送前 N 个成员
      members.resize(MAX_MEMBER_PUSH_CNT);
  }
  pushData.members = members;

  // 错误：推送所有成员
  pushData.members = getAllMembers(); // 可能数量过大
  ```