#pragma once
#include <cstdint>
#include <atomic>
#include <cstddef>
#include <string>
#include <array>
#include <string_view>
#include <vector>
#include <map>
#include <memory>
#include <istream>
#include <ostream>
#include <stdexcept>

namespace vvm {
struct Error : std::runtime_error { using std::runtime_error::runtime_error; };
struct Cancelled : Error { using Error::Error; };
struct Instr { std::string op; std::vector<std::string> args; };
struct Function { std::string name; std::size_t argc=0, locals=0; std::string result; std::vector<std::string> params; std::vector<Instr> code; };
struct Program { std::map<std::string, Function> functions; };
struct Limits {
    std::uint64_t steps=1'000'000;
    std::size_t frame_depth=128, stack_items=4096, list_items=100'000, string_bytes=1'000'000;
    // Cumulative payload/temporary budget, not exact RSS; VM should charge value allocation/copies.
    std::size_t allocation_bytes=64*1024*1024, output_bytes=1*1024*1024;
    // Host-owned cancellation flag must outlive the call. Zero timeout
    // disables cooperative monotonic deadline; maximum is 30 seconds.
    std::uint64_t timeout_ms=0;
    const std::atomic<bool>* cancel=nullptr;
};
// Fixed native ABI shared by verifier and executor. C++17 constexpr data;
// native call validation does not depend on user-provided metadata.
struct NativeSpec {
    std::string_view name; std::size_t count;
    std::array<std::string_view,4> params;
    std::string_view result;
};
inline constexpr NativeSpec natives[] = {
    {"__v8_recEmpty",0,{},"RecordValue"},
    {"__v8_collectionFail",1,{"Int"},"List[Int]"},
    {"__v8_recPushInt",2,{"RecordValue","Int"},"RecordValue"},
    {"__v8_recGetInt",2,{"RecordValue","Int"},"Int"},
    {"__v8_recPushBool",2,{"RecordValue","Bool"},"RecordValue"},
    {"__v8_recGetBool",2,{"RecordValue","Int"},"Bool"},
    {"__v8_recPushFloat",2,{"RecordValue","Float"},"RecordValue"},
    {"__v8_recGetFloat",2,{"RecordValue","Int"},"Float"},
    {"__v8_recPushString",2,{"RecordValue","String"},"RecordValue"},
    {"__v8_recGetString",2,{"RecordValue","Int"},"String"},
    {"__v8_recPushRecord",2,{"RecordValue","RecordValue"},"RecordValue"},
    {"__v8_recGetRecord",2,{"RecordValue","Int"},"RecordValue"},
    {"sortInts",1,{"List[Int]"},"List[Int]"},
    {"parallelSquares",1,{"List[Int]"},"List[Int]"},
    {"binarySearch",2,{"List[Int]","Int"},"Int"},
    {"sortedInts",1,{"List[Int]"},"SortedInts"},
    {"sortedSearch",2,{"SortedInts","Int"},"Int"},
    {"topInts",2,{"List[Int]","Int"},"List[Int]"},
    {"bytesFromHex",1,{"String"},"Bytes"},
    {"bytesToHex",1,{"Bytes"},"String"},
    {"asciiEncode",1,{"String"},"Bytes"},
    {"asciiDecode",1,{"Bytes"},"String"},
    {"latin1Encode",1,{"String"},"Bytes"},
    {"latin1Decode",1,{"Bytes"},"String"},
    {"utf8Encode",1,{"String"},"Bytes"},
    {"utf8Decode",1,{"Bytes"},"String"},
    {"byteLength",1,{"Bytes"},"Int"},
    {"byteAt",2,{"Bytes","Int"},"Int"},
    {"packInts",1,{"List[Int]"},"PackedInts"},
    {"packedCount",1,{"PackedInts"},"Int"},
    {"packedWidth",1,{"PackedInts"},"Int"},
    {"packedAt",2,{"PackedInts","Int"},"Int"},
    {"packedToList",1,{"PackedInts"},"List[Int]"},
    {"packedSerialize",1,{"PackedInts"},"Bytes"},
    {"packedDeserialize",1,{"Bytes"},"PackedInts"},
    {"packedVectorSum",1,{"PackedInts"},"Int"},
    {"packedVectorSumSquares",1,{"PackedInts"},"Int"},
    {"packedVectorAdd",2,{"PackedInts","PackedInts"},"PackedInts"},
    {"packedDot",2,{"PackedInts","PackedInts"},"Int"},
    {"packedParallelDot",2,{"PackedInts","PackedInts"},"Int"},
    {"simdBackend",0,{},"String"},
    {"packedSumWhere",4,{"PackedInts","PackedInts","Int","Int"},"Int"},
    {"packedSum",1,{"PackedInts"},"Int"},
    {"packedSumSquares",1,{"PackedInts"},"Int"},
    {"gzipCompress",2,{"Bytes","Int"},"Bytes"},
    {"gzipDecompress",2,{"Bytes","Int"},"Bytes"},
    {"zstdCompress",2,{"Bytes","Int"},"Bytes"},
    {"zstdDecompress",2,{"Bytes","Int"},"Bytes"},
    {"packPages",4,{"PackedInts","Int","Int","Int"},"PagedPacked"},
    {"pagedCount",1,{"PagedPacked"},"Int"},
    {"pagedAt",2,{"PagedPacked","Int"},"Int"},
    // 1.0 core scalar conversions (vanta/core_natives.py, runtime/numeric.hpp).
    {"intToString",1,{"Int"},"String"},
    {"floatToString",1,{"Float"},"String"},
    {"boolToString",1,{"Bool"},"String"},
    {"intDiv",2,{"Int","Int"},"Int"},
    {"truncateToInt",1,{"Float"},"Int"},
    {"floorToInt",1,{"Float"},"Int"},
    {"ceilToInt",1,{"Float"},"Int"},
    {"roundToInt",1,{"Float"},"Int"},
};
inline const NativeSpec* find_native(std::string_view name) noexcept {
    for(const auto& native:natives)if(native.name==name)return &native;
    return nullptr;
}
// Strict bounded textual bytecode loader/structural CFG verifier.
Program load(std::istream& input);
void verify(const Program& program);
std::size_t arity(const Program& program, const std::string& function);
// Load/verify before execute; runtime enforces tags, initialized locals, signatures and limits.
void execute(const Program& program, std::ostream& output, const Limits& limits);
// Scalar-only host interface; no opaque or capability values can cross.
struct HostValue {
    enum class Kind { Unit, Int, Float, Bool, String };
    Kind kind=Kind::Unit;
    std::int64_t integer=0;
    double number=0;
    bool boolean=false;
    std::string text;
};
HostValue invoke(const Program& program,const std::string& function,
                 const std::vector<HostValue>& args,std::ostream& output,
                 const Limits& limits);

// Immutable, verified, predecoded program with stable owned backing storage.
class PreparedProgram {
    struct Impl;
    std::shared_ptr<const Impl> impl_;
    explicit PreparedProgram(Program program);
    friend PreparedProgram prepare(Program);
    friend PreparedProgram load_prepared(std::istream&);
    friend void execute(const PreparedProgram&,std::ostream&,const Limits&);
    friend HostValue invoke(const PreparedProgram&,const std::string&,
                            const std::vector<HostValue>&,std::ostream&,const Limits&);
public:
    PreparedProgram(const PreparedProgram&)=default;
    PreparedProgram(PreparedProgram&&) noexcept=default;
    PreparedProgram& operator=(const PreparedProgram&)=default;
    PreparedProgram& operator=(PreparedProgram&&) noexcept=default;
    const Function* function(const std::string& name) const;
};
PreparedProgram prepare(Program program);
PreparedProgram load_prepared(std::istream& input);
void execute(const PreparedProgram& program,std::ostream& output,const Limits& limits);
HostValue invoke(const PreparedProgram& program,const std::string& function,
                 const std::vector<HostValue>& args,std::ostream& output,const Limits& limits);
// Size of the compact VM operand/local cell on the current ABI.
std::size_t value_cell_bytes() noexcept;
}
