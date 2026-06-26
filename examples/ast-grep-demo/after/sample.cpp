#include <string>
#include <utility>
#include <vector>

void Use(const std::string& value);
bool FeatureEnabled();

std::vector<int> BuildLargeVector() {
    std::vector<int> result;
    result.push_back(1);
    return std::move(result);
}

void ProcessData(std::string data) {
    std::string local_data = std::move(data);
    Use(data);
}

int HandleRequest(int old_value) {
    if (FeatureEnabled()) {
        return old_value + 100;
    }
    return old_value + 1;
}
