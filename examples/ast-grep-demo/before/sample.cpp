#include <string>
#include <vector>

void Use(const std::string& value);

std::vector<int> BuildLargeVector() {
    std::vector<int> result;
    result.push_back(1);
    return result;
}

void ProcessData(std::string data) {
    std::string local_data = data;
    Use(local_data);
}

int HandleRequest(int old_value) {
    return old_value + 1;
}
