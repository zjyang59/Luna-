---
domain: room
subdomain: pk
description: 房间 PK 连线业务规范，确保连线流程完整、状态一致且错误处理正确
---

# 房间 PK 连线业务规范

## 检查项: PK 连线类型识别与路由
- **描述**: 不同 PK 连线类型（1v1、团战、多人 PK、match 等）必须正确识别并路由到对应的处理逻辑
- **风险值**: 高
- **规范**:
  - 根据协议类型（PCS_PKInvite、PCS_MultiPKInvite 等）和 version 字段正确识别连线类型
  - 每种连线类型必须有独立的 Logic 和 Handle 处理类
  - 不支持的连线类型必须明确拒绝，不能静默失败
  - 连线类型的判断逻辑要与客户端和产品定义保持一致
  - 新增连线类型时，必须在所有相关模块（spider、push、GM）同步支持
- **示例**:
  ```cpp
  // 正确：根据 type 获取对应的 logic
  auto logic = getPkLogic(req->type);
  if (logic == nullptr) {
      LOG(ERROR) << "unsupport pk type:" << req->type;
      return;
  }
  logic->start(uid, req, marshall_res);

  // 错误：未判断连线类型直接处理
  DoublePkLogic::getInstance()->start(uid, req, marshall_res); // 可能不是双人 PK
  ```

## 检查项: 邀请前置条件必须完整检查
- **描述**: PK 邀请发起前必须完成所有前置条件检查，避免无效邀请
- **风险值**: 高
- **规范**:
  - 检查顺序：封禁状态 → 拒绝陌生人 → 勿扰开关 → 黑名单关系
  - match 类型连线可以忽略"拒绝陌生人"和"勿扰"检查，提高匹配成功率
  - 每个检查失败都要返回明确的错误码（PK_RES_INVITE_RES_BAN_LIVE、PK_RES_INVITE_RES_REJECT_STRANGER 等）
  - 检查失败时必须调用 handleConditionFailure 统一处理，包含上报和转发
  - 好友关系检查要使用 show_follow::isFollowed，不能自己实现
- **示例**:
  ```cpp
  // 正确：完整的前置条件检查
  bool check_no_disturb = true;
  if (req->type == ycsdk::group::MATCH_LINE) check_no_disturb = false;
  auto check_status = checkPkCondition(req->uid, req->peerUid, check_no_disturb);
  if (PkInviteCheck::INVITE_CHECK_SUCCESS != check_status) {
      PCS_PKInviteRes res(*req);
      handleConditionFailure(check_status, res);
      return;
  }

  // 错误：跳过前置条件检查
  route_interface::forwardMsgToUser(req->peerUid, req->uri, *req); // 直接转发
  ```

## 检查项: 新连线发起前必须处理上一场连线
- **描述**: 发起新连线前，必须检查并处理发起方和接受方的上一场未结束连线
- **风险值**: 高
- **规范**:
  - 邀请发起方（invite）和接受方（inviteRes）都要检查上一场连线
  - 检查所有连线类型（双人 PK、团战 PK、多人 match），任意一个存在都需要处理
  - 使用 globalPkTypeCheck 检查所有连线类型，不能只检查当前类型
  - 处理上一场连线时，要明确谁是逃跑方（产品规则：谁断开谁逃跑）
  - 新旧逻辑切换要通过配置控制（isGlobalCheck、isProcLast），避免直接上线
- **示例**:
  ```cpp
  // 正确：检查并处理上一场连线
  bool is_check_last = MySvrConfig::getInstance()->isGlobalCheck(req->sessionId);
  bool is_proc_last  = MySvrConfig::getInstance()->isProcLast(req->sessionId);
  if (is_check_last || is_proc_last) {
      RoomAllPkSesssion room_all_pk_session;
      if (PkLogic::globalPkTypeCheck(req->roomId, req->sessionId, room_all_pk_session)) {
          if (is_proc_last) {
              PkLogic::procLastAllPkType(uid, req->seqId, req->uid, req->roomId,
                                        req->sessionId, req->peerUid,
                                        room_all_pk_session, now, true);
          }
      }
  }

  // 错误：只检查当前连线类型
  DoublePkSession session;
  if (handler->getSessionByRoomId(req->roomId, session) == kPkHandleSucc) {
      procLastPk(uid, *req, session, now); // 遗漏其他连线类型
  }
  ```

## 检查项: Session 状态管理与幂等性保护
- **描述**: 使用 sessionId 维护连线状态，通过幂等性保护避免重复处理
- **风险值**: 高
- **规范**:
  - 每个关键操作（invite、inviteRes、start）都要使用 SessionManager 的 isKeyExist 检查是否已处理
  - 已处理的请求可以直接转发，不需要重复执行业务逻辑
  - 处理成功后必须调用 addKey 记录，防止重复处理
  - 幂等键的组成：sessionId + seqId + uri + uid
  - 定时清理过期的幂等键，避免内存泄漏
- **示例**:
  ```cpp
  // 正确：幂等性保护
  if (SessionManager::getInstance()->isKeyExist(req->sessionId, req->seqId,
                                                PCS_PKInvite::uri, uid)) {
      // 已成功处理过，直接转发
      route_interface::forwardMsgToUser(req->peerUid, req->uri, *req);
      return;
  }
  // 执行业务逻辑...
  SessionManager::getInstance()->addKey(req->sessionId, req->seqId,
                                       PCS_PKInvite::uri, uid);

  // 错误：未做幂等性保护
  handler->handleInvite(*req, now); // 可能重复处理
  ```

## 检查项: Session 数据一致性保证
- **描述**: 通过时间戳和大区主点同步机制保证 session 数据的最终一致性
- **风险值**: 高
- **规范**:
  - 每次 session 更新都要刷新时间戳（ts）
  - 同步到兄弟节点和 GM 时，通过时间戳对比保留最新数据
  - 亚洲区主点负责定时同步数据到其他大区，保证最终一致性
  - session 数据存储在 spider 中，启动时从各大区主点全量同步
  - 客户端请求触发增量同步到兄弟节点
- **示例**:
  ```cpp
  // 正确：更新 session 时刷新时间戳
  uint64_t now = bigo::GetTickMsByTimeOfDay();
  req->ts = now;
  if (!handler->handleStart(*req, invite_member->region_id,
                            peer_member->region_id, now)) {
      LOG(ERROR) << "Failed to handle start";
      return;
  }

  // 错误：未刷新时间戳
  handler->handleStart(*req, region_id1, region_id2, 0); // ts 为 0
  ```

## 检查项: 大区路由与选主逻辑
- **描述**: 按照发起方主播的 roomId 进行大区路由，每个大区选主处理数据
- **风险值**: 高
- **规范**:
  - gap & ga 与 room_proxy 按照发起方主播的 roomId 进行机房间一致性 hash
  - 服务按大区选主，每个大区一个主点
  - 选主逻辑：同大区 min(startTime << 32 | serverId)
  - 同一场 PK 连线的数据处理必须落在同一个实例
  - 协议中必须携带连线主播的大区信息和房间 ID 信息
- **示例**:
  ```cpp
  // 正确：使用发起方的 roomId 和大区信息路由
  route_interface::forwardMsgToUser(req->peerUid, req->uri, *req);
  // 内部会根据 req 中的 roomId 和大区信息进行路由

  // 错误：使用错误的路由键
  bigo::RouteRoundRobin(service_name, uri, *req); // 未指定路由键
  ```

## 检查项: 定时推送机制与清理策略
- **描述**: push 服务定时推送 PK 信息到 GM，并清理无效 session
- **风险值**: 中
- **规范**:
  - 每个大区 push 实例根据当前索引分片做 hash，各节点分别处理对应的分片
  - 定时每 10 秒推送一次 PK 连线信息到 GM，再到客户端
  - session 清理条件：sessionId 为 0 超过 N 分钟、成员数无效、超过最大存活时间
- **示例**:
  ```cpp
  // 正确：判断 session 是否无效
  bool is_need_clear = ts_sec + clear_time_max < now;
  if (session.sessionId() == 0 && is_need_clear) {
      LOG(DEBUG) << "Invalid session id == 0";
      return true;
  }
  if (isInvalidMemberSize(session.getMemberSize(), is_need_clear)) {
      LOG(WARNING) << "invalid member size";
      return true;
  }

  // 错误：直接清理未推送的 session
  sessions.erase(session_id); // 未推送到 GM
  ```

## 检查项: 错误码映射与上报完整性
- **描述**: 错误码必须准确映射并完整上报，支持问题排查和监控告警
- **风险值**: 中
- **规范**:
  - 内部检查状态（PkInviteCheck）要映射为客户端错误码（PK_RES_*）
  - 每个错误场景都要有对应的打点上报（ReportDotingData）
  - 关键错误要上报到监控系统（RoomMonitor::reportProcessError）
  - 错误码的语义要与 Wiki 文档保持一致
  - 新增错误码时，要同步更新客户端和监控配置
- **示例**:
  ```cpp
  // 正确：错误码映射和上报
  uint32_t PkLogic::inviteCheckStatus2Rescode(PkInviteCheck s) {
      uint32_t ret = ycsdk::group::PK_RES_SUCCESS;
      switch (s) {
          case PkInviteCheck::INVITE_CHECK_BAN_LIVE:
              ret = ycsdk::group::PK_RES_INVITE_RES_BAN_LIVE;
              break;
          case PkInviteCheck::INVITE_CHECK_REJECT_STRANGER:
              ret = ycsdk::group::PK_RES_INVITE_RES_REJECT_STRANGER;
              break;
          // ...
      }
      return ret;
  }

  // 错误：使用通用错误码
  res.resCode = PK_RES_UNKNOW_ERR; // 丢失具体错误信息
  ```

## 检查项: 参数校验与身份验证
- **描述**: 请求参数必须完整校验，确保 uid 和 roomId 的一致性
- **风险值**: 高
- **规范**:
  - 检查 fromUid 与 req->uid 是否一致
  - 检查 uid 是否是 roomId 的 owner
  - 参数不一致时要上报打点（PK_UID_ERR、PK_ROOMID_ERR）
  - 不能因为参数校验失败而拒绝请求，但要记录日志和打点
  - 关键参数（sessionId、peerUid）不能为 0
- **示例**:
  ```cpp
  // 正确：参数校验
  if (uid != req->uid) {
      room_common::ReportDotingData doting(PK_UID_ERR, 1);
      LOG(ERROR) << "not equal. fromUid:" << uid << " req.uid:" << req->uid;
  }
  uint64_t owner = uid;
  room_common::RoomDataQuery::getOwnerByGid(req->roomId, owner);
  if (uid != owner) {
      room_common::ReportDotingData doting(PK_ROOMID_ERR, 1);
      LOG(ERROR) << "not owner. uid:" << uid << " owner:" << owner;
  }

  // 错误：未校验参数
  getDoublePkLogic()->invite(uid, req, marshall_res); // 直接处理
  ```

