#include "vvm.hpp"
#include <iostream>
#include <sstream>
#include <string>
#include <vector>
#if defined(__linux__) || defined(__APPLE__)
#include <pthread.h>
#endif

using namespace vvm;
namespace {
int passes=0;
void check(bool cond,const std::string& label) {
    if (!cond) throw std::runtime_error("failed: "+label);
    ++passes;
}
Instr inst(std::string op,std::initializer_list<std::string> args={}) {
    return Instr{std::move(op),args};
}
Function func(std::string name,std::vector<Instr> code,std::string ret="Unit",
              std::vector<std::string> params={},std::size_t locals=0) {
    Function f;
    f.name=std::move(name);f.argc=params.size();f.locals=locals;f.result=std::move(ret);
    f.params=std::move(params);f.code=std::move(code);return f;
}
Program program(std::initializer_list<Instr> code,std::size_t locals=0) {
    Program p;p.functions["main"]=func("main",code,"Unit",{},locals);return p;
}
std::string run(const Program& p,Limits lim={}) {
    std::ostringstream out; execute(p,out,lim);return out.str();
}
#if defined(__linux__) || defined(__APPLE__)
// Recurses 126 guest calls deep and runs gzipCompress at the deepest point.
// Found by the AI pre-review to overflow host threads with <= 128 KiB stacks.
const char* deep_recursion_vbc=
    "VANTA-BC 3\nFUNC r 1 1 Int Int\nLOAD 0\nPUSHI 0\nEQ\nJF 11\nPUSHS -\n"
    "CALL bytesFromHex 1\nPUSHI 6\nCALL gzipCompress 2\nPOP\nPUSHI 0\nRET\n"
    "LOAD 0\nPUSHI 1\nSUB\nCALL r 1\nRET\nEND\n"
    "FUNC main 0 0 Unit\nPUSHI 126\nCALL r 1\nPRINT\nPOP\nPUSHU\nRET\nEND\nDONE\n";
struct StackRun { const Program* program; std::string outcome; };
void* run_on_thread(void* raw) {
    auto* job=static_cast<StackRun*>(raw);
    try {std::ostringstream out;execute(*job->program,out,Limits{});job->outcome="ok:"+out.str();}
    catch(const Error& e) {job->outcome=std::string("error:")+e.what();}
    return nullptr;
}
// Runs the program on a new thread with the given stack size; a crash here
// fails the whole test binary.
std::string run_with_stack(const Program& p,std::size_t bytes) {
    StackRun job{&p,""};
    pthread_attr_t attr;pthread_attr_init(&attr);pthread_attr_setstacksize(&attr,bytes);
    pthread_t thread;
    if(pthread_create(&thread,&attr,run_on_thread,&job)!=0) throw std::runtime_error("pthread_create failed");
    pthread_join(thread,nullptr);pthread_attr_destroy(&attr);
    return job.outcome;
}
#endif
void rejects(const Program& p,const std::string& message,const std::string& label,Limits lim={}) {
    bool matched=false;
    try {run(p,lim);} catch(const Error& e) {matched=std::string(e.what()).find(message)!=std::string::npos;}
    check(matched,label);
}
}
int main() {
    try {
        auto p=program({inst("PUSHI",{"40"}),inst("PUSHI",{"2"}),inst("ADD"),inst("STORE",{"0"}),
            inst("LOAD",{"0"}),inst("PRINT"),inst("POP"),inst("PUSHS",{"e282acf09f9880"}),inst("LEN"),
            inst("PRINT"),inst("RET")},1);
        check(run(p)=="42\n2\n","arithmetic; initialized local; Unicode");
        check(run(program({inst("PUSHI",{"-9"}),inst("PUSHI",{"4"}),inst("MOD"),inst("PRINT"),inst("RET")}))=="3\n","floor modulo");
        check(run(program({inst("PUSHI",{"9"}),inst("PUSHI",{"-4"}),inst("MOD"),inst("PRINT"),inst("RET")}))=="-3\n","negative divisor");
        check(run(program({inst("PUSHI",{"-9223372036854775808"}),inst("PUSHI",{"-1"}),inst("MOD"),inst("PRINT"),inst("RET")}))=="0\n","minimum modulo");
        // 1.0 core scalar conversions.
        auto call1=[](std::string push,std::string arg,std::string fn){
            return program({inst(push,{arg}),inst("CALL",{fn,"1"}),inst("PRINT"),inst("RET")});};
        auto div2=[](std::string a,std::string b){
            return program({inst("PUSHI",{a}),inst("PUSHI",{b}),inst("CALL",{"intDiv","2"}),inst("PRINT"),inst("RET")});};
        check(run(div2("-17","5"))=="-4\n" && run(div2("17","-5"))=="-4\n" && run(div2("-17","-5"))=="3\n","intDiv floors");
        check(run(div2("-9223372036854775808","1"))=="-9223372036854775808\n","intDiv minimum by one");
        rejects(div2("1","0"),"division by zero","intDiv by zero");
        rejects(div2("-9223372036854775808","-1"),"integer overflow","intDiv overflow");
        check(run(call1("PUSHI","-42","intToString"))=="-42\n","intToString");
        check(run(call1("PUSHF","0.1","floatToString"))=="0.1\n","floatToString");
        check(run(call1("PUSHB","0","boolToString"))=="false\n","boolToString");
        check(run(call1("PUSHF","-2.5","truncateToInt"))=="-2\n" && run(call1("PUSHF","-2.5","floorToInt"))=="-3\n"
              && run(call1("PUSHF","-2.5","ceilToInt"))=="-2\n" && run(call1("PUSHF","-2.5","roundToInt"))=="-3\n","Float to Int modes");
        check(run(call1("PUSHF","0.49999999999999994","roundToInt"))=="0\n","round below half");
        check(run(call1("PUSHF","-9223372036854775808.0","floorToInt"))=="-9223372036854775808\n","Float to Int lower edge");
        rejects(call1("PUSHF","9223372036854775808.0","truncateToInt"),"Float to Int conversion out of range","Float to Int upper edge");
        rejects(call1("PUSHF","1e300","roundToInt"),"Float to Int conversion out of range","Float to Int huge");
        rejects(call1("PUSHI","5","truncateToInt"),"native argument type mismatch","Float to Int requires Float");
        check(run(program({inst("PUSHI",{"9007199254740993"}),inst("PUSHF",{"9007199254740992.0"}),inst("GT"),inst("PRINT"),inst("RET")}))=="true\n","precise mixed ordering");
        check(run(program({inst("PUSHF",{"5e-324"}),inst("PRINT"),inst("POP"),inst("PUSHF",{"1000000000000000.0"}),inst("PRINT"),inst("RET")}))=="5e-324\n1000000000000000.0\n","subnormal and float formatting");
        p=program({inst("PUSHI",{"7"}),inst("PUSHI",{"4"}),inst("PUSHI",{"9"}),inst("PUSHI",{"2"}),inst("PUSHI",{"4"}),inst("LIST",{"5"}),
            inst("DUP"),inst("CALL",{"sortInts","1"}),inst("DUP"),inst("PRINT"),inst("POP"),inst("PUSHI",{"7"}),inst("CALL",{"binarySearch","2"}),
            inst("PRINT"),inst("POP"),inst("PUSHI",{"2"}),inst("CALL",{"topInts","2"}),inst("PRINT"),inst("RET")});
        check(run(p)=="[2, 4, 4, 7, 9]\n3\n[9, 7]\n","native list operations");
        p=program({inst("PUSHI",{"19"}),inst("CALL",{"double","1"}),inst("PRINT"),inst("RET")});
        p.functions["double"]=func("double",{inst("LOAD",{"0"}),inst("PUSHI",{"2"}),inst("MUL"),inst("RET")},"Int",{"Int"},1);
        check(run(p)=="38\n","function call");
        rejects(program({inst("PUSHI",{"9223372036854775807"}),inst("PUSHI",{"1"}),inst("ADD"),inst("POP"),inst("PUSHU"),inst("RET")}),"integer overflow","overflow add");
        rejects(program({inst("PUSHI",{"-9223372036854775808"}),inst("PUSHI",{"-1"}),inst("MUL"),inst("POP"),inst("PUSHU"),inst("RET")}),"integer overflow","overflow mul");
        rejects(program({inst("PUSHF",{"1e308"}),inst("PUSHF",{"1e308"}),inst("MUL"),inst("POP"),inst("PUSHU"),inst("RET")}),"non-finite","overflow float");
        rejects(program({inst("PUSHI",{"8"}),inst("PUSHI",{"0"}),inst("DIV"),inst("POP"),inst("PUSHU"),inst("RET")}),"division by zero","zero division");
        rejects(program({inst("PUSHI",{"1"}),inst("PUSHB",{"1"}),inst("ADD"),inst("POP"),inst("PUSHU"),inst("RET")}),"numeric operands","type confusion");
        rejects(program({inst("PUSHI",{"1"}),inst("JF",{"2"}),inst("PUSHU"),inst("RET")}),"requires Bool","branch type");
        rejects(program({inst("LOAD",{"0"}),inst("PRINT"),inst("RET")},1),"uninitialized","uninitialized local");
        rejects(program({inst("PUSHS",{"736563726574"}),inst("UNTRUST"),inst("PRINT"),inst("RET")}),"opaque","untrusted print");
        rejects(program({inst("PUSHS",{"736563726574"}),inst("UNTRUST"),inst("LIST",{"1"}),inst("PRINT"),inst("RET")}),"opaque","recursive untrusted print");
        rejects(program({inst("PUSHS",{"736563726574"}),inst("UNTRUST"),inst("LIST",{"1"}),inst("LIST",{"0"}),inst("EQ"),inst("PRINT"),inst("RET")}),"opaque","recursive untrusted comparison even unequal length");
        p=program({inst("PUSHB",{"1"}),inst("CALL",{"double","1"}),inst("PRINT"),inst("RET")});
        p.functions["double"]=func("double",{inst("LOAD",{"0"}),inst("RET")},"Int",{"Int"},1);
        rejects(p,"argument type mismatch","function argument type check");
        p=program({inst("PUSHI",{"1"}),inst("CALL",{"double","1"}),inst("PRINT"),inst("RET")});
        p.functions["double"]=func("double",{inst("PUSHB",{"1"}),inst("RET")},"Int",{"Int"},1);
        rejects(p,"result type mismatch","function return type check");
        rejects(program({inst("PUSHB",{"1"}),inst("LIST",{"1"}),inst("CALL",{"sortInts","1"}),inst("PRINT"),inst("RET")}),"native expected List[Int]","native list element check");
        rejects(program({inst("PUSHI",{"5"}),inst("PUSHI",{"2"}),inst("LIST",{"2"}),inst("PUSHI",{"5"}),inst("CALL",{"binarySearch","2"}),inst("PRINT"),inst("RET")}),"sorted collection","native binary search sorted requirement");
        Limits lim;lim.steps=20;rejects(program({inst("JMP",{"0"})}),"step budget","loop instruction limit",lim);
        lim=Limits{};lim.frame_depth=4; p=program({inst("CALL",{"main","0"}),inst("RET")}); rejects(p,"call depth","recursive depth",lim);
        lim=Limits{};lim.stack_items=1;rejects(program({inst("PUSHI",{"1"}),inst("PUSHI",{"2"}),inst("ADD"),inst("PRINT"),inst("RET")}),"operand stack limit","stack budget",lim);
        lim=Limits{};lim.allocation_bytes=10;rejects(program({inst("PUSHU"),inst("RET")}),"allocation budget","payload budget",lim);
        lim=Limits{};lim.output_bytes=2;rejects(program({inst("PUSHI",{"100"}),inst("PRINT"),inst("RET")}),"output budget","output budget",lim);
        lim=Limits{};lim.list_items=1;rejects(program({inst("PUSHI",{"1"}),inst("PUSHI",{"2"}),inst("LIST",{"2"}),inst("PRINT"),inst("RET")}),"oversized collection","list budget",lim);
        lim=Limits{};lim.string_bytes=1;rejects(program({inst("PUSHS",{"6162"}),inst("PRINT"),inst("RET")}),"string byte limit","string budget",lim);
        rejects(program({inst("PUSHS",{"c080"}),inst("PRINT"),inst("RET")}),"UTF-8","UTF8 validation");
        check(run(program({inst("PUSHI",{"-9"}),inst("PUSHI",{"4"}),inst("LIST",{"2"}),inst("CALL",{"parallelSquares","1"}),inst("PRINT"),inst("RET")}))=="[81, 16]\n","parallel native");
        rejects(program({inst("PUSHI",{"9223372036854775807"}),inst("LIST",{"1"}),inst("CALL",{"parallelSquares","1"}),inst("PRINT"),inst("RET")}),"parallel square overflow","parallel native overflow");
        p=program({inst("PUSHI",{"-5"}),inst("PUSHI",{"2"}),inst("PUSHI",{"2"}),inst("PUSHI",{"8"}),inst("LIST",{"4"}),inst("CALL",{"sortedInts","1"}),inst("STORE",{"0"}),
            inst("LOAD",{"0"}),inst("PUSHI",{"2"}),inst("CALL",{"sortedSearch","2"}),inst("PRINT"),inst("POP"),
            inst("LOAD",{"0"}),inst("PUSHI",{"7"}),inst("CALL",{"sortedSearch","2"}),inst("PRINT"),inst("RET")},1);
        check(run(p)=="1\n-1\n","sorted immutable view duplicate and absent");
        rejects(program({inst("PUSHI",{"2"}),inst("PUSHI",{"1"}),inst("LIST",{"2"}),inst("CALL",{"sortedInts","1"}),inst("POP"),inst("PUSHU"),inst("RET")}),"sorted collection","reject unsorted construction");
        rejects(program({inst("LIST",{"0"}),inst("PUSHI",{"0"}),inst("CALL",{"sortedSearch","2"}),inst("PRINT"),inst("RET")}),"native argument type","cannot forge sorted type");
        rejects(program({inst("LIST",{"0"}),inst("CALL",{"sortedInts","1"}),inst("PRINT"),inst("RET")}),"opaque","sorted must be opaque");
        p=program({inst("PUSHS",{"76616e7461"}),inst("CALL",{"utf8Encode","1"}),inst("PUSHI",{"3"}),inst("CALL",{"zstdCompress","2"}),
            inst("PUSHI",{"5"}),inst("CALL",{"zstdDecompress","2"}),inst("CALL",{"utf8Decode","1"}),inst("PRINT"),inst("RET")});
        check(run(p)=="vanta\n","native zstd round trip");
        auto z=p;
        z.functions.at("main").code[4].args[0]="4";
        rejects(z,"size exceeds limit","zstd bounded decompression");
        auto malformed=program({inst("PUSHS",{"3238623532666664"}),inst("CALL",{"bytesFromHex","1"}),inst("PUSHI",{"8"}),inst("CALL",{"zstdDecompress","2"}),inst("POP"),inst("PUSHU"),inst("RET")});
        rejects(malformed,"zstd","zstd malformed input");
        lim=Limits{};lim.allocation_bytes=1024*1024;
        rejects(p,"allocation budget","zstd workspace charge",lim);
        rejects(program({inst("PUSHF",{"1e-999"}),inst("PRINT"),inst("RET")}),"invalid Float","underflow literal");
        rejects(program({inst("PUSHF",{"1.0junk"}),inst("PRINT"),inst("RET")}),"invalid Float","float trailing junk");
        check(run(program({inst("PUSHF",{"-0.0"}),inst("PRINT"),inst("RET")}))=="-0.0\n","preserve negative zero");
        // A prepared loop still charges every tick; execution semantics retain
        // jump targets and slot types after operands are parsed once.
        p=program({inst("PUSHI",{"0"}),inst("STORE",{"0"}),inst("LOAD",{"0"}),inst("PUSHI",{"1"}),inst("ADD"),inst("STORE",{"0"}),inst("LOAD",{"0"}),inst("PUSHI",{"99"}),inst("LT"),inst("JT",{"2"}),inst("LOAD",{"0"}),inst("PRINT"),inst("RET")},1);
        check(run(p)=="99\n","predecoded loop and slots");
        lim=Limits{};lim.steps=10;rejects(p,"step budget","predecoded loop budget",lim);
        p=program({inst("PUSHI",{"3"}),inst("PUSHI",{"5"}),inst("LIST",{"2"}),inst("CALL",{"packInts","1"}),
            inst("PUSHI",{"4"}),inst("PUSHI",{"6"}),inst("LIST",{"2"}),inst("CALL",{"packInts","1"}),
            inst("CALL",{"packedParallelDot","2"}),inst("PRINT"),inst("RET")});
        check(run(p)=="42\n","packed parallel dot VM serial SIMD parity");
        // Host frame consistency checks revalidate the CRC each time the
        // immutable frame is serialized. Repeated calls must charge work
        // proportionally even though the byte buffer is not copied.
        std::vector<Instr> serialization;
        for(unsigned i=0;i<2048;++i)serialization.push_back(inst("PUSHI",{"0"}));
        serialization.push_back(inst("LIST",{"2048"}));
        serialization.push_back(inst("CALL",{"packInts","1"}));
        serialization.push_back(inst("STORE",{"0"}));
        for(unsigned i=0;i<100;++i){
            serialization.push_back(inst("LOAD",{"0"}));
            serialization.push_back(inst("CALL",{"packedSerialize","1"}));
            serialization.push_back(inst("POP"));
        }
        serialization.push_back(inst("PUSHU"));
        serialization.push_back(inst("RET"));
        Program serialization_program;
        serialization_program.functions["main"]=func("main",std::move(serialization),"Unit",{},1);
        lim=Limits{};lim.steps=10000;
        rejects(serialization_program,"step budget","serialization CRC work charged",lim);
        lim.steps=40000;
        check(run(serialization_program,lim).empty(),"serialization within budget");
        std::atomic<bool> cancelled{true};
        lim=Limits{};lim.cancel=&cancelled;
        rejects(program({inst("PUSHU"),inst("RET")}),"cancelled","pre-cancelled guest",lim);
        lim=Limits{};lim.steps=100'000'000;lim.timeout_ms=1;
        rejects(program({inst("JMP",{"0"})}),"deadline","cooperative loop deadline",lim);
        lim.timeout_ms=30001;
        rejects(program({inst("PUSHU"),inst("RET")}),"invalid execution timeout","timeout cap",lim);
#if defined(__linux__) || defined(__APPLE__)
        {
            std::istringstream in(deep_recursion_vbc);
            auto deep=load(in);verify(deep);
            for(std::size_t kib: {64u,96u,128u}) {
                auto outcome=run_with_stack(deep,kib*1024);
                check(outcome=="ok:0\n" || outcome=="error:native stack limit exceeded",
                      "small host stack ends cleanly ("+std::to_string(kib)+" KiB): "+outcome);
            }
            check(run_with_stack(deep,8u*1024*1024)=="ok:0\n","deep recursion on 8 MiB stack");
        }
#endif
        std::cout<<"VVM execution tests passed: "<<passes<<'\n';
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<e.what()<<'\n';return 1;
    }
}
