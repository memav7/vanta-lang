#include "vvm.hpp"
#include "sandbox.hpp"
#include <charconv>
#include <fstream>
#include <iostream>
#include <string_view>

namespace {
std::uint64_t number(std::string_view s, std::uint64_t lo, std::uint64_t hi) {
    std::uint64_t n=0;
    auto [end, err] = std::from_chars(s.data(),s.data()+s.size(),n);
    if(err != std::errc{} || end != s.data()+s.size() || n<lo || n>hi)
        throw vvm::Error("invalid runtime limit");
    return n;
}
void usage(std::ostream& out) {
    out << "VVM 1.0.0-rc6 - Vanta bytecode VM\n"
           "Usage: vvm verify FILE.vbc | vvm run FILE.vbc [--max-steps N] [--allocation-mib N] [--timeout-ms N] [--sandbox strict]\n"
           "Limits are VM semantics; strict Linux syscall policy is optional on this trusted-host CLI.\n";
}
}
int main(int argc,char** argv) {
    try {
        if(argc==2 && std::string_view(argv[1])=="--version"){
            std::cout<<"VVM 1.0.0-rc6 (VANTA-BC 3; reads VBC 2/3)\n"; return 0;
        }
        if(argc<3){usage(std::cerr);return 1;}
        const std::string mode(argv[1]);
        if(mode!="run" && mode!="verify"){usage(std::cerr);return 1;}
        vvm::Limits limits;
        bool strict=false;
        for(int i=3;i<argc;i+=2) {
            if(mode!="run" || i+1>=argc) throw vvm::Error("invalid command options");
            const std::string flag(argv[i]);
            if(flag=="--max-steps") limits.steps=number(argv[i+1],1,100'000'000);
            else if(flag=="--timeout-ms") limits.timeout_ms=number(argv[i+1],1,30000);
            else if(flag=="--allocation-mib") limits.allocation_bytes=static_cast<std::size_t>(number(argv[i+1],1,256))*1024*1024;
            else if(flag=="--sandbox" && std::string_view(argv[i+1])=="strict") strict=true;
            else throw vvm::Error("unknown runtime option");
        }
        std::ifstream input(argv[2],std::ios::binary);
        if(!input) throw vvm::Error("cannot open bytecode file");
        // Trusted loader and input descriptor exist before restricting syscalls.
        // No guest bytes are parsed until the requested policy is installed.
        if(strict && !vvm::isolation::install_strict()) {
            std::cerr<<"VVM strict syscall policy unavailable\n"; return 125;
        }
        if(mode=="verify") {
            (void)vvm::load(input);
            std::cout<<"OK: structural bytecode verification passed\n";return 0;
        }
        auto program=vvm::load_prepared(input);
        vvm::execute(program,std::cout,limits);
        // A buffered write may fail only at flush (for example RLIMIT_FSIZE).
        // Never report a successful partial result in that case.
        std::cout.flush();
        if(!std::cout) throw vvm::Error("output write failed");
        return 0;
    } catch(const vvm::Error& e) {
        std::cerr<<"VVM rejected: "<<e.what()<<"\n";
        return 1;
    } catch(const std::bad_alloc&) {
        std::cerr<<"VVM rejected: allocation failed\n"; return 1;
    } catch(const std::exception&) {
        std::cerr<<"VVM rejected: runtime error\n"; return 1;
    }
}
