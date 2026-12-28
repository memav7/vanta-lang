#include "vvm.hpp"
#include <cstdint>
#include <sstream>
#include <string>

// Exercise loading, static verification, decoding and bounded execution.
// Only documented guest errors are acceptable; crashes and unexpected
// exceptions are findings. Resource limits apply to every input.
extern "C" int LLVMFuzzerTestOneInput(const uint8_t* data, size_t size) {
    if (size > 65536) return 0;
    try {
        std::istringstream in(std::string(reinterpret_cast<const char*>(data), size));
        auto program = vvm::load_prepared(in);
        vvm::Limits limits;
        limits.steps = 512;
        limits.frame_depth = 12;
        limits.stack_items = 128;
        limits.list_items = 256;
        limits.string_bytes = 4096;
        limits.allocation_bytes = 128 * 1024;
        limits.output_bytes = 4096;
        limits.timeout_ms = 100;
        std::ostringstream out;
        vvm::execute(program, out, limits);
    } catch (const vvm::Error&) {}
    return 0;
}
