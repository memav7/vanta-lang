// libFuzzer target: load, verify and then execute VANTA-BC 3 bytecode.
// fuzz_verify.cpp stops at the verifier; this target runs every input the
// verifier accepts under tight VM limits. Any outcome other than a clean
// result or a vvm::Error (runtime fault, limit fault) is a bug, and ASan and
// UBSan report memory errors and undefined behaviour. The corpus is seeded
// with bytecode compiled from the examples (see ci/fuzz.sh).
#include "vvm.hpp"
#include <cstdint>
#include <sstream>
#include <string>

extern "C" int LLVMFuzzerTestOneInput(const uint8_t* data, size_t size) {
    if (size > 65536) return 0;
    vvm::Program program;
    try {
        std::istringstream in(std::string(reinterpret_cast<const char*>(data), size));
        program = vvm::load(in);
        vvm::verify(program);
    } catch (const vvm::Error&) {
        return 0;  // Rejected before execution: covered by fuzz_verify.
    }
    vvm::Limits limits;
    limits.steps = 20'000;
    limits.frame_depth = 64;
    limits.stack_items = 1024;
    limits.list_items = 10'000;
    limits.string_bytes = 64 * 1024;
    limits.allocation_bytes = 8 * 1024 * 1024;
    limits.output_bytes = 64 * 1024;
    std::ostringstream out;
    try {
        vvm::execute(program, out, limits);
    } catch (const vvm::Error&) {
        // Runtime and limit faults are expected outcomes.
    }
    return 0;
}
