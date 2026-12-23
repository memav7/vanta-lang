#include "vvm.hpp"
#include <cstdint>
#include <sstream>
#include <string>
extern "C" int LLVMFuzzerTestOneInput(const uint8_t* data, size_t size) {
    if (size > 65536) return 0;
    try {
        std::istringstream in(std::string(reinterpret_cast<const char*>(data), size));
        vvm::verify(vvm::load(in));
    } catch (const vvm::Error&) {}
    return 0;
}
