# STL与内存管理规范

## 1. STL容器使用
**检查点：**
- [ ] 从std::map查找是否使用[]或at
- [ ] 是否重复查找同一个key
- [ ] 是否未使用引用导致拷贝
**风险值：** 中
**解决方案：**
- 从`std::map`容器中查找key对应值，推荐一次查找，使用引用避免拷贝
- 使用find而不是[]或at，避免意外插入元素或抛异常
**最小示例：**
```cpp
// ✓ 正确：推荐一次查找，使用引用避免拷贝
std::map<int, std::string> data;
auto it = data.find(key);
if (it != data.end()) {
    process(it->second); // 使用引用，避免拷贝
}

// ✗ 错误：可能意外插入元素，且效率较低
std::map<int, std::string> data;
if (data[key] != "") { // 如果key不存在，会插入一个默认构造的value
    process(data[key]); // 再次查找，重复计算
}

// ✗ 错误：两次查找操作
auto it = data.find(key);
if (it != data.end()) {
    process(data[key]); // 再次查找，效率低
}
```

## 2. 内存管理 - 智能指针
**检查点：**
- [ ] 是否使用裸指针管理动态内存
- [ ] 是否滥用std::shared_ptr
- [ ] 是否使用NULL或0表示空指针
**风险值：** 高
**解决方案：**
- 动态内存管理应尽量使用`std::unique_ptr`来表示所有权语义
- 当其他代码需要访问该对象时，传递const引用、原始指针或拷贝值，而不是转移所有权
- 除非对象经过仔细思考是会被共享，否则请勿滥用`std::shared_ptr`
- 使用nullptr而不是NULL或0来表示空指针
**最小示例：**
```cpp
// ✓ 正确
class ObjectWithResource {
public:
    Object* getResource() const {
        return m_res.get(); // 正确，ObjectWithResource自己管理资源
    }
    void transferResource(ObjectWithResource& other) { // 正确，明确的转移语义
        other.m_res = std::move(m_res);
    }
private:
    std::unique_ptr<Object> m_res;
};

// 推荐：使用nullptr表示空指针
int* ptr = nullptr;
if (ptr == nullptr) {
    // 处理空指针
}

// ✗ 错误
class Object {
public:
    static std::shared_ptr<Object> singleton(); // 错误，单例是明显的非共享语义
};

// 错误：使用NULL或0表示空指针
int* ptr = NULL; // 不推荐
int* ptr2 = 0;   // 不推荐，应该使用nullptr
```
