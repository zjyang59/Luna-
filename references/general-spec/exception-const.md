# 异常与整型边界规范

## 1. 异常处理
**检查点：**
- [ ] 是否抛出异常
- [ ] 是否使用可能抛异常的函数（atoi/stoi/std::map::at等）
- [ ] json解析是否过度依赖try catch
**风险值：** 高
**解决方案：**
- 禁止抛出异常
- 谨慎使用可能抛异常的函数：`atoi`、`stoi`、`std::map::at`等
- 字符串、整型转换使用统一封装
- json解析先判断字段存在性、检查字段类型，再获取值
**最小示例：**
```cpp
// ✓ 正确：json解析推荐
bool parse_user(const Json::Value& root) {
    // 检查字段存在性
    if (!root.isMember("id")) {
        return false;
    }
    
    // 检查字段类型
    if (!root["id"].isInt()) {
        return false;
    }
    
    // 安全获取值
    int id = root["id"].asInt();
    return true;
}

// std::map查找推荐：使用find而不是at
std::map<int, std::string> data;
auto it = data.find(key);
if (it != data.end()) {
    process(it->second);
}

// ✗ 错误：使用at可能抛异常
std::map<int, std::string> data;
std::string value = data.at(key); // 如果key不存在会抛异常

// ✗ 错误：使用可能抛异常的转换函数
int num = std::stoi(str); // 转换失败会抛异常

// ✗ 错误：过度依赖try catch进行json解析
try {
    int id = root["id"].asInt(); // 如果字段不存在或类型不匹配可能抛异常
} catch(...) {
    return false;
}
```

## 2. 整型
**检查点：**
- [ ] 是否使用不定宽整型（int/long等）
- [ ] 是否在非id场景使用无符号类型
- [ ] 有符号和无符号类型是否混合运算
**风险值：** 中
**解决方案：**
- 要确保整型宽度时，使用定宽整型：int8_t, int16_t, int32_t, int64_t等
- 除了用来表示id，其他情况都不应该使用无符号类型
- 有符号类型可能会隐式类型提升为无符号类型，导致难以调试
**最小示例：**
```cpp
// ✓ 正确
int32_t count = 0;
int64_t user_id = 123456;

// ✗ 错误：混合运算
int x;
unsigned int y;
x * y // x将类型提升为unsigned int，可能导致溢出
```
