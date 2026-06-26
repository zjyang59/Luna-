---
domain: room
subdomain: broadcast
description: 公屏消息业务规范，确保公屏消息检查完整、上报准确且处理逻辑符合产品约束
---

# 公屏消息业务规范

## 检查项: 检查链完整性与顺序
- **描述**: 公屏消息处理必须按照固定顺序执行完整的检查链，任何检查失败都应立即返回
- **风险值**: 高
- **规范**:
  - 检查顺序必须遵循：基础校验 → 权限检查 → 内容校验 → 敏感词检测 → 下发处理
  - 每个检查失败后必须立即返回，不能继续执行后续逻辑
  - 新增检查项时，必须明确其在检查链中的位置，避免破坏现有检查顺序
  - 检查链的调整需要评估对现有业务的影响，特别是返回码和上报逻辑
- **示例**:
  ```cpp
  // 正确：检查失败立即返回
  if (!chat_check::isFromUidAndSrvIdValid(fromUid, req, sg)) {
      bigo::MarshallAnswer(res.uri, RES_SUCCESS, res, response);
      return;
  }

  // 错误：检查失败后继续执行
  if (!chat_check::isFromUidAndSrvIdValid(fromUid, req, sg)) {
      hasError = true;
  }
  // 继续执行其他逻辑...
  ```

## 检查项: 检查结果必须上报
- **描述**: 所有公屏消息的检查结果（成功或失败）都必须调用 reportUserChatEvent 进行上报
- **风险值**: 高
- **规范**:
  - 每个检查失败的分支都必须调用 reportUserChatEvent 上报失败原因
  - 上报参数必须包含完整的上下文信息：owner、room_id、fromUid、tag、country、reason、msg
  - 上报的 reason 必须与实际失败原因一致，不能使用通用的错误码
  - 成功下发的消息也必须上报 Reason_Succ
  - 上报前必须调用 getReportReserve 获取扩展字段
- **示例**:
  ```cpp
  // 正确：检查失败时上报详细信息
  if (chat_check::isUnderAge(fromUid, text, msg, req, sg, country_code)) {
      res.resCode = PCS_ChatRoomBroadcastRes::BROADCAST_RES_SUCCESS;
      bigo::MarshallAnswer(res.uri, RES_SUCCESS, res, response);
      // 内部已调用 reportUserChatEvent
      return;
  }

  // 错误：检查失败但未上报
  if (someCheck()) {
      return; // 缺少上报
  }
  ```

## 检查项: 配置驱动的检查项必须有兜底
- **描述**: 依赖配置的检查项（如白名单、国家码限制）必须有明确的兜底策略
- **风险值**: 中
- **规范**:
  - 配置拉取失败时，必须有明确的兜底逻辑（放行或拦截）
  - 兜底策略必须与产品需求对齐，不能随意决定
  - 配置为空和配置拉取失败要区分处理
  - 配置相关的检查失败要有独立的监控和告警
- **示例**:
  ```cpp
  // 正确：配置拉取失败有兜底
  if (!room_common::UserDbGw::getRoomCountryCode(text.owner, ownerCountry)) {
      // 产品确认，拿不到国家码时，也允许发送图片
      room_common::ReportDotingData dotingRes(WNoGetOwnerCCPicText, 1);
      break; // 继续后续逻辑
  }

  // 错误：配置拉取失败直接拦截
  if (!getConfig(config)) {
      return false; // 未明确兜底策略
  }
  ```

## 检查项: 频控维度必须明确
- **描述**: 频控检查必须明确是 uid 维度、room 维度还是 uid+room 维度
- **风险值**: 高
- **规范**:
  - uid 维度频控：同一用户在不同房间的发送频率限制
  - room 维度频控：同一房间内所有用户的发送频率限制
  - uid+room 维度频控：同一用户在同一房间的发送频率限制
  - 频控维度必须与产品需求一致，不能混淆
  - 频控失败的返回码要区分不同维度（如 BROADCAST_RES_TOO_FREQUENT vs RES_CONSTRAIN）
- **示例**:
  ```cpp
  // 正确：uid+room 维度频控
  if (ServiceImpl::getInstance()->isUidTagTimeLimited(req, text.tag)) {
      res.resCode = RES_CONSTRAIN;
      // 上报 Reason_Constrain
      return true;
  }

  // 正确：room 维度频控
  if (ServiceImpl::getInstance()->isConstrainTheMsg(text.tag, req->room_id)) {
      res.resCode = RES_CONSTRAIN;
      // 上报 Reason_SvrMsgConstrain
      return true;
  }
  ```

## 检查项: 参数校验必须完整且分类明确
- **描述**: JSON 参数校验必须覆盖格式、类型、长度、业务语义等多个层面
- **风险值**: 高
- **规范**:
  - 先校验 JSON 格式是否合法，再校验字段类型
  - 字段类型校验要明确（如 isString、isDigitString）
  - 长度限制要根据 tag 类型区分（普通文本 160 字节，其他类型可能不同）
  - 业务语义校验（如 msg 是否为空）要根据 tag 类型判断
  - 每种校验失败都要返回明确的错误码，不能使用通用错误码
- **示例**:
  ```cpp
  // 正确：分层校验
  if (!reader.parse(text.content, root, false)) return INVALID_JSON_FORMAT;
  if (!root.isObject()) return INVALID_JSON_FORMAT;
  if (root.isMember("n") && !root["n"].isString()) return NOT_STRING_TYPE;
  name = root["n"].asString();
  if (name.length() > CHAT_NAME_MAX_LENGTH) return NAME_TOO_LONG;

  // 错误：校验不完整
  name = root["n"].asString(); // 未校验类型
  ```

## 检查项: 特殊消息类型必须有独立处理逻辑
- **描述**: 不同 tag 的消息类型有不同的业务规则，必须有独立的处理分支
- **风险值**: 中
- **规范**:
  - 礼物消息（NORMAL_GIFT_TEXT、COIN_GIFT_TEXT）不走敏感词检查，直接转发
  - 图片消息（LIVE_ROOM_PIC）需要同步机审
  - 特定 tag（FOLLOW_OWNER_TEXT、SHARE_LIVING_TEXT）需要频控
  - 非文本 uri（如 PCS_MoodChatReq）直接透传到 gm
  - 新增 tag 类型时，必须明确其处理逻辑和检查项
- **示例**:
  ```cpp
  // 正确：礼物消息独立处理
  if (chat_check::isGiftTagMsg(fromUid, text, msg, req, sg, country_code, res, response)) {
      trySaveMessage(text, req, response);
      return; // 不走后续敏感词检查
  }

  // 正确：图片消息同步机审
  if (!chat_check::canSendImage(fromUid, text, req, sg, country_code, reportReserve, res)) {
      bigo::MarshallAnswer(res.uri, RES_SUCCESS, res, response);
      return;
  }
  ```

## 检查项: 返回码必须与客户端对齐
- **描述**: 返回给客户端的 resCode 必须与客户端处理逻辑对齐，不能随意修改
- **风险值**: 高
- **规范**:
  - 内部错误码和客户端返回码要明确区分
  - 客户端静默封禁的场景返回 BROADCAST_RES_SUCCESS
  - 需要客户端提示的场景返回明确的错误码（如 BROADCAST_RES_TOO_FREQUENT）
  - 修改返回码前必须与客户端确认影响
  - 返回码的语义要与实际失败原因一致
- **示例**:
  ```cpp
  // 正确：客户端静默封禁
  if (chat_check::isUnderAge(fromUid, text, msg, req, sg, country_code)) {
      res.resCode = PCS_ChatRoomBroadcastRes::BROADCAST_RES_SUCCESS; // 客户端静默
      bigo::MarshallAnswer(res.uri, RES_SUCCESS, res, response);
      return;
  }

  // 正确：客户端提示
  if (resCode == MSG_TOO_FREQUENTLY) {
      res.resCode = PCS_ChatRoomBroadcastRes::BROADCAST_RES_TOO_FREQUENT; // 客户端提示
      break;
  }
  ```

## 检查项: 敏感词检查必须区分场景
- **描述**: 敏感词检查要根据消息类型、用户身份、业务场景区分处理
- **风险值**: 高
- **规范**:
  - 礼物消息、表情消息不走敏感词检查
  - 核心用户（core user）使用不同的 srcId 进行检查
  - 命中敏感词后，根据 hit_type 决定是拦截还是推审
  - 推审时要补充完整的上下文信息（host_uid、room_id、deviceId 等）
  - 命中敏感词且需要单发给主播时，主播自己发的不再单发
- **示例**:
  ```cpp
  // 正确：根据用户身份选择 srcId
  auto srcId = room_common::KeywordsSearch::kSrcIdChat;
  if (Utils::isCoreUser(uint32_t(ctx.uid))) {
      srcId = room_common::KeywordsSearch::kSrcIdChatCore;
  }

  // 正确：命中敏感词单发给主播
  if (is_transfer_to_owner && (req->uid != safe_owner)) {
      NotifyManager::sendTextBroadcastToUid(safe_owner, req);
  }
  ```
