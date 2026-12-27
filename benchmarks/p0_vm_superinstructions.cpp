// In-process prepared VM benchmark; compile with the matching runtime/execute.cpp
// and runtime/verify.cpp. Ordinary global operator new counts are measured in
// a separate pass; no RSS or total system allocator claim is made.
#include "vvm.hpp"
#include <chrono>
#include <cstdlib>
#include <ctime>
#include <iostream>
#include <new>
#include <sstream>
#include <string>
#include <vector>

namespace {
thread_local bool tracking=false;
thread_local std::uint64_t allocations=0;
thread_local std::uint64_t bytes=0;
}
void* operator new(std::size_t n) {
    if(void* p=std::malloc(n?n:1)) {
        if(tracking){++allocations; bytes+=n;}
        return p;
    }
    throw std::bad_alloc();
}
void* operator new[](std::size_t n){return ::operator new(n);}
[[gnu::noinline]] void operator delete(void* p) noexcept {std::free(p);}
[[gnu::noinline]] void operator delete[](void* p) noexcept {std::free(p);}
[[gnu::noinline]] void operator delete(void* p,std::size_t) noexcept {std::free(p);}
[[gnu::noinline]] void operator delete[](void* p,std::size_t) noexcept {std::free(p);}

using namespace vvm;
namespace {
Instr op(std::string name,std::initializer_list<std::string> args={}) {
    return {std::move(name),args};
}
Function fn(std::string name,std::vector<Instr> code,std::string type,
            std::vector<std::string> params={},std::size_t locals=0) {
    return {std::move(name),params.size(),locals,std::move(type),std::move(params),std::move(code)};
}
Program workload(std::string mode) {
    Program p;
    p.functions["main"]=fn("main",{op("PUSHU"),op("RET")},"Unit");
    std::vector<Instr> code{op("PUSHI",{"0"}),op("STORE",{"1"})};
    const auto start=code.size();
    if(mode=="call" || mode=="wide"){
        code.push_back(op("LOAD",{"1"}));
        if(mode=="wide"){
            for(unsigned i=1;i<8;++i)code.push_back(op("PUSHI",{"1"}));
            code.push_back(op("CALL",{"step","8"}));
            std::vector<Instr> step{op("LOAD",{"0"})};
            for(unsigned i=1;i<8;++i){step.push_back(op("LOAD",{std::to_string(i)}));step.push_back(op("ADD"));}
            step.push_back(op("RET"));
            p.functions["step"]=fn("step",std::move(step),"Int",std::vector<std::string>(8,"Int"),8);
        } else {
            code.push_back(op("CALL",{"step","1"}));
            p.functions["step"]=fn("step",{op("LOAD",{"0"}),op("PUSHI",{"1"}),op("ADD"),op("RET")},"Int",{"Int"},1);
        }
    } else {
        code.push_back(op("LOAD",{"1"}));
        code.push_back(op("PUSHI",{"1"}));
        code.push_back(op("ADD"));
    }
    code.push_back(op("STORE",{"1"}));
    code.push_back(op("LOAD",{"1"}));
    code.push_back(op("LOAD",{"0"}));
    code.push_back(op("LT"));
    code.push_back(op("JT",{std::to_string(start)}));
    code.push_back(op("LOAD",{"1"}));
    code.push_back(op("RET"));
    p.functions["bench"]=fn("bench",std::move(code),"Int",{"Int"},2);
    return p;
}
}
int main(int argc,char** argv) {
    try {
        if(argc!=2)throw std::runtime_error("specify call, wide, scalar or scalar-controlled");
        std::string mode=argv[1];
        const bool controlled=mode=="scalar-controlled";
        if(controlled)mode="scalar";
        if(mode!="call" && mode!="wide" && mode!="scalar")throw std::runtime_error("unknown workload");
        const int iterations=100000;
        const auto expected=mode=="wide"?iterations*7:iterations;
        auto p=prepare(workload(mode));
        std::ostringstream sink;
        Limits lim;
        std::atomic<bool> cancel{false};
        if(controlled)lim.cancel=&cancel;
        lim.steps=20000000;
        lim.allocation_bytes=256*1024*1024;
        HostValue n;
        n.kind=HostValue::Kind::Int;n.integer=expected;
        std::vector<HostValue> input{n};
        auto run=[&](){
            const auto result=invoke(p,"bench",input,sink,lim);
            if(result.kind!=HostValue::Kind::Int || result.integer!=expected)
                throw std::runtime_error("checksum mismatch");
        };
        run();
        const auto cpu_start=std::clock();
        auto start=std::chrono::steady_clock::now();
        run();
        const auto ns=std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-start).count();
        const auto cpu_end=std::clock();
        if(cpu_start==static_cast<std::clock_t>(-1) || cpu_end==static_cast<std::clock_t>(-1))
            throw std::runtime_error("CPU clock unavailable");
        const auto cpu_ns=static_cast<std::int64_t>(1e9*(cpu_end-cpu_start)/CLOCKS_PER_SEC);
        tracking=true;
        run();
        tracking=false;
        std::cout<<"{\"ns\":"<<ns<<",\"cpu_ns\":"<<cpu_ns<<",\"new_calls\":"<<allocations<<",\"new_bytes\":"<<bytes
                 <<",\"checksum\":"<<expected<<"}\n";
    } catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
