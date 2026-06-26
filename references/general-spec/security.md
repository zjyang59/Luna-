# 安全设计规范

## 1. 输入与访问控制
**检查点：**
- [ ] API/定时任务是否有白名单（Consumer 除外）
- [ ] 分页、金额、边界、空值是否校验
- [ ] 敏感字段是否按调用方身份做脱敏或裁剪返回
**风险值：** 高
**解决方案：**
- 统一参数校验中间层
- 白名单失败快速返回并记录日志
- 根据调用方身份控制字段可见范围，手机号、邮箱、证件号、详细地址等敏感字段默认不直接透出
**最小示例：**
```cpp
if (!white_list_.Allow(uid)) return;
if (page < 1 || size > 100) return;

if (req.uid() != profile.uid() && !IsAdmin(req.uid())) {
    res.set_phone(MaskPhone(profile.phone()));
    res.clear_email();
}
```

## 2. 协议与兼容性
**检查点：**
- [ ] YY 嵌套结构是否避免新增字段
- [ ] string 字段长度是否受 INT16 限制并告警
- [ ] 接口新增字段/错误码是否向前兼容
**风险值：** 高
**解决方案：**
- 协议变更前执行兼容性评审
- 上线前进行老版本回归验证
**最小示例：**
```cpp
if (payload.size() > INT16_MAX) return Err("payload_too_large");
```

## 3. 可用性与降级
**检查点：**
- [ ] 关键路径是否有降级策略
- [ ] 非核心调用是否缩短超时
- [ ] 瓶颈接口是否有限频
**风险值：** 高
**解决方案：**
- 明确降级开关与兜底返回
- 超时、限频参数按压测数据配置
**最小示例：**
```cpp
if (!downstream_ok) return FallbackResp();
```
