#include "vvm.hpp"
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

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
void rejects(const Program& p,const std::string& message,const std::string& label,Limits lim={}) {
    bool matched=false;
    try {run(p,lim);} catch(const Error& e) {matched=std::string(e.what()).find(message)!=std::string::npos;}
    check(matched,label);
}
}
int main() {
    try {
        // Verified typed guest exceptions unwind across calls, discard
        // expression operands, and cannot catch fatal VM traps.
        auto caught=program({inst("TRY",{"8"}),inst("PUSHI",{"10"}),
            inst("PUSHI",{"7"}),inst("CALL",{"boom","1"}),inst("ADD"),
            inst("POP"),inst("ENDTRY"),inst("JMP",{"10"}),
            inst("PRINT"),inst("POP"),inst("PUSHU"),inst("RET")});
        caught.functions["boom"]=func("boom",{inst("LOAD",{"0"}),inst("THROW")},"Int",{"Int"},1);
        check(run(caught)=="7\n","exception unwinds call and clears operands");
        auto repeated=program({inst("PUSHI",{"0"}),inst("STORE",{"0"}),
            inst("LOAD",{"0"}),inst("PUSHI",{"50"}),inst("LT"),inst("JF",{"18"}),
            inst("TRY",{"12"}),inst("PUSHI",{"1"}),inst("CALL",{"boom","1"}),
            inst("POP"),inst("ENDTRY"),inst("JMP",{"13"}),inst("POP"),
            inst("LOAD",{"0"}),inst("PUSHI",{"1"}),inst("ADD"),inst("STORE",{"0"}),
            inst("JMP",{"2"}),inst("LOAD",{"0"}),inst("PRINT"),inst("RET")},1);
        repeated.functions["boom"]=caught.functions["boom"];
        Limits bounded;bounded.frame_depth=2;bounded.stack_items=3;
        check(run(repeated,bounded)=="50\n","repeated unwind releases frame and live operand budgets");
        auto fatal=program({inst("TRY",{"8"}),inst("PUSHI",{"9223372036854775807"}),
            inst("PUSHI",{"1"}),inst("ADD"),inst("POP"),inst("ENDTRY"),
            inst("PUSHU"),inst("RET"),inst("PRINT"),inst("RET")});
        rejects(fatal,"overflow","overflow is not catchable");
        auto uncaught=program({inst("PUSHI",{"12345"}),inst("THROW")});
        rejects(uncaught,"uncaught guest exception","uncaught payload not exposed");
        rejects(program({inst("PUSHS",{"78"}),inst("THROW")}),"throw requires Int","throw payload verified");
        rejects(program({inst("ENDTRY"),inst("PUSHU"),inst("RET")}),"invalid ENDTRY","unmatched handler rejected");
        rejects(program({inst("TRY",{"0"}),inst("PUSHU"),inst("RET")}),"handler must be forward","backward handler rejected");
        rejects(program({inst("TRY",{"4"}),inst("JMP",{"5"}),inst("ENDTRY"),inst("JMP",{"5"}),
            inst("POP"),inst("PUSHU"),inst("RET")}),"inconsistent exception handlers","cross-region join rejected");
        auto nested=program({inst("TRY",{"9"}),inst("TRY",{"5"}),inst("PUSHI",{"42"}),
            inst("THROW"),inst("ENDTRY"),inst("THROW"),inst("ENDTRY"),inst("PUSHU"),
            inst("RET"),inst("PRINT"),inst("RET")});
        check(run(nested)=="42\n","nested handler rethrow");
        auto p=program({inst("PUSHI",{"40"}),inst("PUSHI",{"2"}),inst("ADD"),inst("STORE",{"0"}),
            inst("LOAD",{"0"}),inst("PRINT"),inst("POP"),inst("PUSHS",{"e282acf09f9880"}),inst("LEN"),
            inst("PRINT"),inst("RET")},1);
        check(run(p)=="42\n2\n","arithmetic; initialized local; Unicode");
        check(run(program({inst("PUSHI",{"-9"}),inst("PUSHI",{"4"}),inst("MOD"),inst("PRINT"),inst("RET")}))=="3\n","floor modulo");
        check(run(program({inst("PUSHI",{"9"}),inst("PUSHI",{"-4"}),inst("MOD"),inst("PRINT"),inst("RET")}))=="-3\n","negative divisor");
        check(run(program({inst("PUSHI",{"-9223372036854775808"}),inst("PUSHI",{"-1"}),inst("MOD"),inst("PRINT"),inst("RET")}))=="0\n","minimum modulo");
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
        // Inline/heap local tables and borrowed CALL argument tails: the
        // caller holds one live operand underneath eight ordered arguments.
        p=program({inst("PUSHI",{"99"}),inst("PUSHI",{"1"}),inst("PUSHI",{"2"}),inst("PUSHI",{"3"}),
            inst("PUSHI",{"4"}),inst("PUSHI",{"5"}),inst("PUSHI",{"6"}),inst("PUSHI",{"7"}),
            inst("PUSHI",{"8"}),inst("CALL",{"wide","8"}),inst("ADD"),inst("PRINT"),inst("RET")});
        p.functions["wide"]=func("wide",{inst("LOAD",{"0"}),inst("LOAD",{"7"}),inst("SUB"),inst("RET")},
                                "Int",std::vector<std::string>(8,"Int"),8);
        check(run(p)=="92\n","grown caller stack, wide callee, argument order");
        lim=Limits{};lim.stack_items=8;
        rejects(p,"operand stack limit","grown caller still bounded",lim);
        lim.stack_items=9;
        check(run(p,lim)=="92\n","grown caller exact stack bound");
        // The consumed argument is not live on the caller stack. The
        // unrelated caller operand remains live during nested execution.
        p=program({inst("PUSHI",{"9"}),inst("PUSHI",{"3"}),inst("CALL",{"twice","1"}),inst("ADD"),inst("PRINT"),inst("RET")});
        p.functions["twice"]=func("twice",{inst("LOAD",{"0"}),inst("PUSHI",{"2"}),inst("MUL"),inst("RET")},"Int",{"Int"},1);
        lim=Limits{};lim.stack_items=2;
        rejects(p,"operand stack limit","nested stack counts caller prefix",lim);
        lim.stack_items=3;
        check(run(p,lim)=="15\n","nested stack excludes consumed arguments");
        // Returning an immutable heap payload via a callee must keep its
        // owner alive after the borrowed argument tail has been destroyed.
        p=program({inst("PUSHS",{"616263"}),inst("CALL",{"echo","1"}),inst("DUP"),inst("ADD"),inst("PRINT"),inst("RET")});
        p.functions["echo"]=func("echo",{inst("LOAD",{"0"}),inst("RET")},"String",{"String"},1);
        check(run(p)=="abcabc\n","borrowed string ownership survives return");
        p=program({inst("CALL",{"zero","0"}),inst("PRINT"),inst("RET")});
        p.functions["zero"]=func("zero",{inst("PUSHI",{"42"}),inst("RET")},"Int");
        check(run(p)=="42\n","zero-argument call on an empty stack");
        p=program({inst("PUSHI",{"12"}),inst("CALL",{"recur","1"}),inst("PRINT"),inst("RET")});
        p.functions["recur"]=func("recur",{inst("LOAD",{"0"}),inst("PUSHI",{"0"}),inst("EQ"),inst("JF",{"6"}),
            inst("PUSHI",{"0"}),inst("RET"),inst("LOAD",{"0"}),inst("PUSHI",{"1"}),inst("SUB"),
            inst("CALL",{"recur","1"}),inst("RET")},"Int",{"Int"},1);
        lim=Limits{};lim.stack_items=2;
        check(run(p,lim)=="0\n","recursive argument ownership and stack accounting");
        lim.frame_depth=4;
        rejects(p,"call depth","recycled locals cannot bypass recursion bound",lim);
        // Budget boundaries deliberately calculated in the same test on
        // baseline and optimized VM builds; neither optimization grants
        // free ticks or allocation credits. Printed values are comparative.
        auto minimum=[&](bool step_limit){
            std::size_t lo=1,hi=65536;
            while(lo<hi){
                auto mid=lo+(hi-lo)/2;
                Limits testlim;
                if(step_limit)testlim.steps=mid;else testlim.allocation_bytes=mid;
                try {run(p,testlim);hi=mid;}
                catch(const Error& e){
                    const auto expected=step_limit?"step budget":"allocation budget";
                    if(std::string(e.what()).find(expected)==std::string::npos)throw;
                    lo=mid+1;
                }
            }
            return lo;
        };
        const auto required_steps=minimum(true),required_bytes=minimum(false);
        lim=Limits{};lim.steps=required_steps;
        check(run(p,lim)=="0\n","recursive exact fuel threshold");
        --lim.steps;
        rejects(p,"step budget","recursive fuel threshold minus one",lim);
        lim=Limits{};lim.allocation_bytes=required_bytes;
        check(run(p,lim)=="0\n","recursive exact allocation threshold");
        --lim.allocation_bytes;
        rejects(p,"allocation budget","recursive allocation threshold minus one",lim);
        std::cout<<"recursive frame budget thresholds: steps="<<required_steps
                 <<" allocation_bytes="<<required_bytes<<'\n';
        std::atomic<bool> cancelled{true};
        lim=Limits{};lim.cancel=&cancelled;
        rejects(program({inst("PUSHU"),inst("RET")}),"cancelled","pre-cancelled guest",lim);
        lim=Limits{};lim.steps=100'000'000;lim.timeout_ms=1;
        rejects(program({inst("JMP",{"0"})}),"deadline","cooperative loop deadline",lim);
        lim.timeout_ms=30001;
        rejects(program({inst("PUSHU"),inst("RET")}),"invalid execution timeout","timeout cap",lim);
        // Internal decoded local superinstructions retain every original
        // program counter, type/overflow check, fuel and logical allocation.
        // A false cancellation flag intentionally forces the ordinary path
        // so both paths can be compared under exactly the same bytecode.
        p=program({inst("PUSHI",{"0"}),inst("STORE",{"0"}),
            inst("LOAD",{"0"}),inst("PUSHI",{"1"}),inst("ADD"),inst("STORE",{"0"}),
            inst("LOAD",{"0"}),inst("PUSHI",{"20"}),inst("LT"),inst("JT",{"2"}),
            inst("LOAD",{"0"}),inst("PRINT"),inst("RET")},1);
        std::atomic<bool> not_cancelled{false};
        auto outcome=[](const Program& p,const Limits& l) {
            try {return "ok:"+run(p,l);} catch(const Error& e){return "error:"+std::string(e.what());}
        };
        auto compare_paths=[&](const Program& prog,const Limits& baseline) {
            auto controlled=baseline;controlled.cancel=&not_cancelled;
            return outcome(prog,baseline)==outcome(prog,controlled);
        };
        check(run(p)=="20\n","warm fused arithmetic and branch loop");
        bool same=true;
        for(std::uint64_t budget=1;budget<190;++budget) {
            Limits b;b.steps=budget;same &= compare_paths(p,b);
        }
        check(same,"superinstruction fuel trap precedence and exact threshold");
        same=true;
        for(auto capacity:{std::size_t(1),std::size_t(2),std::size_t(3),std::size_t(4)}) {
            Limits b;b.stack_items=capacity;
            for(std::size_t alloc=350;alloc<1000;++alloc){
                b.allocation_bytes=alloc;same &= compare_paths(p,b);
            }
        }
        check(same,"superinstruction stack and allocation threshold parity");
        auto branch_into=program({inst("PUSHI",{"10"}),inst("STORE",{"0"}),
            inst("PUSHB",{"1"}),inst("JF",{"6"}),inst("PUSHI",{"20"}),inst("JMP",{"7"}),
            inst("LOAD",{"0"}),inst("PUSHI",{"3"}),inst("ADD"),inst("STORE",{"0"}),
            inst("LOAD",{"0"}),inst("PRINT"),inst("RET")},1);
        check(run(branch_into)=="23\n","branch into interior of a fused pattern");
        branch_into.functions.at("main").code[2].args[0]="0";
        check(run(branch_into)=="13\n","same pattern ordinary entry");
        auto overflow=program({inst("PUSHI",{"9223372036854775807"}),inst("STORE",{"0"}),
            inst("PUSHI",{"1"}),inst("PUSHI",{"2"}),inst("ADD"),inst("POP"),
            inst("LOAD",{"0"}),inst("PUSHI",{"1"}),inst("ADD"),inst("STORE",{"0"}),
            inst("PUSHU"),inst("RET")},1);
        rejects(overflow,"integer overflow","warm fast-path overflow checked");
        same=true;
        for(std::uint64_t budget=6;budget<14;++budget) {
            Limits b;b.steps=budget;same &= compare_paths(overflow,b);
        }
        check(same,"warm overflow versus low fuel trap ordering");
        auto mixed=program({inst("PUSHF",{"2.5"}),inst("STORE",{"0"}),
            inst("PUSHI",{"1"}),inst("PUSHI",{"2"}),inst("ADD"),inst("POP"),
            inst("LOAD",{"0"}),inst("PUSHI",{"1"}),inst("ADD"),inst("STORE",{"0"}),
            inst("LOAD",{"0"}),inst("PUSHI",{"4"}),inst("LT"),inst("JF",{"16"}),
            inst("PUSHI",{"42"}),inst("PRINT"),inst("RET")},1);
        // Both successors must have the verified return stack shape.
        mixed.functions.at("main").code[13].args[0]="17";
        mixed.functions.at("main").code.push_back(inst("PUSHU"));
        mixed.functions.at("main").code.push_back(inst("RET"));
        check(run(mixed)=="42\n" && compare_paths(mixed,Limits{}),"mixed Float falls back to original path");
        auto arith=program({inst("PUSHI",{"8"}),inst("STORE",{"0"}),inst("PUSHI",{"3"}),inst("STORE",{"1"}),
            inst("PUSHI",{"1"}),inst("PUSHI",{"2"}),inst("ADD"),inst("POP"),
            inst("LOAD",{"0"}),inst("LOAD",{"1"}),inst("SUB"),inst("STORE",{"2"}),
            inst("LOAD",{"2"}),inst("LOAD",{"1"}),inst("MUL"),inst("STORE",{"0"}),
            inst("LOAD",{"0"}),inst("PRINT"),inst("RET")},3);
        check(run(arith)=="15\n" && compare_paths(arith,Limits{}),"local-local checked subtraction and multiplication");
        std::cout<<"VVM execution tests passed: "<<passes<<'\n';
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<e.what()<<'\n';return 1;
    }
}
