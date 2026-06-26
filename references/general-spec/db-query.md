# 数据库查询规范

## 1. 公共库优先
**检查点：**
- [ ] SQL 构建是否通过 knowledge-base skill 搜索 common-cpp 库中 sql_format 代码使用
- [ ] SQL 执行是否通过 knowledge-base skill 搜索 common-cpp 库中 mysql 代码使用
**风险值：** 中
**解决方案：**
- 使用前通过 knowledge-base skill 搜索 common-cpp 库中 sql_format、mysql，按库中示例使用；减少手写 SQL 风险
- common-cpp 库中 sql_format/mysql 未覆盖时，文档标注原因并评估沉淀
**最小示例：**
```cpp
SETUP_MYSQL_CONTEXT(ctx);
mysql_wrapper->query(sql, &result, instance, ctx);
```

## 2. 分页与参数
**检查点：**
- [ ] 是否避免大 `OFFSET`
- [ ] `page/size` 是否做上下界校验
**风险值：** 高
**解决方案：**
- 优先基于有序字段翻页
- 参数越界直接拒绝
**最小示例：**
```sql
SELECT * FROM t WHERE id < ? ORDER BY id DESC LIMIT 10;
```

## 3. 索引与慢查询
**检查点：**
- [ ] SQL 是否命中索引
- [ ] 是否有慢查询监控
- [ ] 变更是否经过 DBA 确认
**风险值：** 高
**解决方案：**
- 发布前执行 explain 与压测
- 慢查询超阈值自动告警
**最小示例：**
```cpp
if (cost_ms > kSlowSqlMs) Alarm("slow_sql");
```
