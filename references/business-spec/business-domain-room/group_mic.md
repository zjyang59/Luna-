---
domain: room
subdomain: group_mic
description: 连麦业务规范，确保麦位状态一致、并发写冲突解决、操作时序正确
---

# 连麦业务规范

## 检查项: 麦位状态流转必须符合状态机约束
- **描述**: 麦位状态有明确的流转规则，不能跳跃或逆向流转
- **风险值**: 高
- **规范**:
  - 麦位状态包括：Unlock(空闲)、Reserved(预留)、Temp_Reserved(临时预留)、Free_Reserved(自由连麦预留)、MicEnabled(上麦)、MicDisabled(禁麦)、Lock(锁麦)
  - 正常连麦流程：Unlock → Reserved → MicEnabled → Unlock
  - 自由连麦流程：Unlock → Temp_Reserved → Free_Reserved → MicEnabled → Unlock
  - 状态变更必须检查当前状态是否允许目标状态
  - 状态变更必须更新时间戳(timestamp)，用于版本控制和冲突检测
  - 禁止直接从 MicEnabled 跳转到 Reserved，必须先回到 Unlock
- **示例**:
  ```cpp
  // 正确：检查当前状态
  if (micUser.status == MicSeat_Unlock_c) {
      reserveMicSeat(micInfoIt, uid, invite.sessId, now, MicSeat_Reserved_c);
      rc = true;
  } else if (micUser.uid == uid) {
      // 同一用户重复操作，允许
  } else {
      // 麦位被占用，返回错误
      res.resCode = MicLink_Mic_Occupation;
  }
  
  // 错误：未检查当前状态直接修改
  micUser.status = MicSeat_Reserved_c; // 可能覆盖已上麦用户
  ```

## 检查项: 麦位并发写必须使用时间戳版本控制
- **描述**: 多个服务节点或客户端并发操作同一麦位时，必须通过时间戳检测冲突
- **风险值**: 高
- **规范**:
  - 每次麦位状态变更必须更新 timestamp 为当前毫秒时间戳
  - 写入前必须检查 timestamp，如果本地 timestamp 大于等于请求 timestamp，拒绝写入
  - 使用 setMicTimestamp() 统一设置时间戳，确保单调递增
  - 恢复数据时，只接受 timestamp 更大的数据
  - 时间戳冲突时，后到的请求应返回失败，不能静默覆盖
- **示例**:
  ```cpp
  // 正确：检查时间戳版本
  if (data.timestamp > info.timestamp) {
      info.timestamp = data.timestamp;
      info.uid = data.uid;
      info.status = data.status;
  } else {
      CLOG(INFO, "do not update mic status, my_ts %lu, ts %lu", 
           info.timestamp, data.timestamp);
      return; // 拒绝旧数据
  }
  
  // 错误：直接覆盖不检查版本
  info.timestamp = data.timestamp;
  info.uid = data.uid; // 可能覆盖更新的数据
  ```

## 检查项: 连麦邀请必须验证主播权限
- **描述**: 只有房间主播才能发起连麦邀请，必须严格校验
- **风险值**: 高
- **规范**:
  - 邀请请求的 fromUid 必须等于房间 owner
  - 权限校验失败返回 MicLink_Permission_Denied_c
  - 不能信任客户端传递的 fromUid，必须使用协议层解析的真实 uid
  - 主播离线的永续房，需要特殊处理自由连麦场景
  - 封禁检查：主播被黑麦封禁时不能邀请用户上麦
- **示例**:
  ```cpp
  // 正确：验证主播权限
  if (getGroupOwner() != invite.fromUid) {
      CLOG(ERROR, "fromUid:%u is NOT the room owner", invite.fromUid);
      res.resCode = MicLink_Permission_Denied_c;
      return;
  }
  
  // 正确：检查主播封禁状态
  if (room_common::ban_server::isBannedBlackMick(invite.fromUid)) {
      inviteAck.resCode = MicLink_Owner_Ban_Black_Mick;
      __forwardMsgToUser(inviteAck.fromUid, inviteAck.uri, inviteAck);
      invite.resCode = MicLink_Owner_Ban_Black_Mick;
      __forwardMsgToUser(invite.targetUid, invite.uri, invite);
      return inviteAck.resCode;
  }
  
  // 错误：未验证权限
  reserveMicSeat(uid, sessId, now); // 任何人都能预留麦位
  ```

## 检查项: 连麦目标用户必须通过合法性检查
- **描述**: 被邀请上麦的用户必须满足业务约束
- **风险值**: 高
- **规范**:
  - 机器人用户(isRobot)不能上麦，返回 MicLink_Linker_Robot
  - 游客用户(isNoLoginUser)不能上麦，返回 MicLink_Linker_Not_Supported
  - 被封禁用户(isBannedMick)不能上麦，返回 MicLink_Linker_BannedMic
  - 约会房需要检查白名单(checkDateWhiteList)
  - 用户已在其他麦位时，必须先清理旧麦位(checkAndCleanDirtyMicInfo)
- **示例**:
  ```cpp
  // 正确：完整的用户合法性检查
  if (room_common::isRobot(invite.targetUid)) {
      inviteAck.resCode = MicLink_Linker_Robot;
      __forwardMsgToUser(inviteAck.fromUid, inviteAck.uri, inviteAck);
      return inviteAck.resCode;
  }
  
  if (room_common::isNoLoginUser(invite.targetUid)) {
      inviteAck.resCode = MicLink_Linker_Not_Supported;
      __forwardMsgToUser(inviteAck.fromUid, inviteAck.uri, inviteAck);
      return inviteAck.resCode;
  }
  
  if (room_common::ban_server::isBannedMick(invite.targetUid)) {
      inviteAck.resCode = MicLink_Linker_BannedMic;
      __forwardMsgToUser(inviteAck.fromUid, inviteAck.uri, inviteAck);
      return inviteAck.resCode;
  }
  
  // 错误：未检查用户合法性
  reserveMicSeat(invite.targetUid, invite.sessId, now); // 直接预留
  ```

## 检查项: 用户换麦位必须清理旧麦位数据
- **描述**: 同一用户从一个麦位切换到另一个麦位时，必须清理旧麦位
- **风险值**: 高
- **规范**:
  - 用户上麦成功后，调用 checkAndCleanDirtyMicInfo 清理其他麦位上的该用户
  - 清理时必须检查 uid 匹配且麦位号不是新麦位
  - 清理时必须更新旧麦位状态为 Unlock，uid 设为 0
  - 清理时必须上报下麦事件(kFreeMicSeatSwitch)
  - 清理时必须同步给其他节点和推送给客户端
  - 清理时必须清理超时任务(cleanMicLinkTimeout)
- **示例**:
  ```cpp
  // 正确：清理旧麦位
  void GroupInfo::checkAndCleanDirtyMicInfo(uint32_t uid, uint16_t newMicNum, uint64_t now) {
      for (auto& pair : m_micInfo) {
          uint16_t seat = pair.first;
          MicUserStatusTime& micSeat = pair.second;
          
          if (seat != newMicNum && micSeat.uid == uid) {
              // 上报下麦事件
              uint32_t duration = getMicDuration(seat);
              SRV->reportMicActionInfo(micSeat.sessId, m_gid, micSeat.uid,
                  PSS_ReportMicActionInfo::kStopAction, seat, 0,
                  0, PSS_ReportMicActionInfo::kFreeMicSeatSwitch, duration);
              
              // 重置麦位
              resetMicInfo(now, micSeat);
              m_micStartTime[seat] = 0;
              
              // 清理超时任务
              CHM->cleanMicLinkTimeout(m_gid, seat, uid);
              
              // 推送变更
              m_micPushData.change[seat] = m_micInfo[seat];
          }
      }
  }
  
  // 错误：未清理旧麦位
  m_uid2MicSeat[uid] = newMicNum; // 用户同时占用多个麦位
  ```

## 检查项: 麦位操作必须加锁保护
- **描述**: 麦位数据涉及多线程访问，必须正确加锁
- **风险值**: 高
- **规范**:
  - 读写麦位数据时使用 m_micDataMutex 保护
  - 锁的粒度要合理，避免在锁内进行耗时操作(如网络请求、数据库查询)
  - 推送数据的构建可以在锁内，但发送要在锁外
  - 定时器访问房间列表时，先拷贝一份再遍历，避免长时间持锁
  - 避免嵌套锁，防止死锁
- **示例**:
  ```cpp
  // 正确：加锁保护
  void GroupInfo::handleMicLinkInvite(PMicLinkInvite& invite, PMicLinkInviteAck& res, bool& rc) {
      std::lock_guard<bthread_mutex_t> mutex(m_micDataMutex);
      
      uint64_t now = getCurrentMSTime();
      MicInfoTypeItr micInfoIt = m_micInfo.find(invite.micNum);
      if (micInfoIt == m_micInfo.end()) {
          res.resCode = MicLink_Mic_Err_c;
          return;
      }
      
      MicUserStatusTime& micUser = micInfoIt->second;
      if (micUser.status == MicSeat_Unlock_c) {
          reserveMicSeat(micInfoIt, uid, invite.sessId, now, MicSeat_Reserved_c);
          rc = true;
      }
  }
  
  // 错误：未加锁
  MicUserStatusTime& micUser = m_micInfo[invite.micNum]; // 多线程不安全
  micUser.uid = uid;
  ```

## 检查项: 连麦版本号必须正确设置和校验
- **描述**: 连麦协议有版本演进，必须根据版本号处理不同逻辑
- **风险值**: 中
- **规范**:
  - version 字段标识客户端支持的连麦版本
  - VERSION_SEAT_NUM_1(0)：只支持1个麦位
  - VERSION_SEAT_NUM_2(1)：支持2个麦位
  - VERSION_SEAT_NUM_MULTI(2)：支持多麦位，数量由 roomAttr2 决定
  - VERSION_SCREEN_SHARE(3)：支持屏幕共享
  - 服务端记录房间的 m_micLinkVersion，取所有用户的最大版本
  - 版本不匹配时，限制功能或返回错误
- **示例**:
  ```cpp
  // 正确：根据版本限制功能
  bool GroupInfo::checkMicLinkInviteVersionLimit(PMicLinkInvite& invite) {
      if (invite.version < VERSION_SEAT_NUM_MULTI) {
          uint32_t seatNum = getSeatNum(invite.version);
          if (invite.micNum > seatNum) {
              CLOG(ERROR, "version %u not support micNum %u", 
                   invite.version, invite.micNum);
              return false;
          }
      }
      return true;
  }
  
  // 正确：更新房间版本
  void GroupInfo::setMicLinkVersion(uint32_t version) {
      if (m_micLinkVersion == VERSION_INVALID || version > m_micLinkVersion) {
          m_micLinkVersion = version;
      }
  }
  
  // 错误：忽略版本差异
  reserveMicSeat(invite.micNum, uid, sessId); // 可能超出客户端支持范围
  ```