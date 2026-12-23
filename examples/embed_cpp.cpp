// Compile source to verified VBC first:
// python3 -m vanta compile examples/embedding.vanta -o build/embedding.vbc
// Link the example against the native embedding ABI library. See docs/EMBEDDING.md.
#include "../runtime/embed.h"
#include <array>
#include <fstream>
#include <iostream>
#include <memory>

int main() {
    // Never accept unbounded artifact size, even from a host file.
    constexpr std::size_t max=4u*1024u*1024u;
    std::ifstream in("build/embedding.vbc",std::ios::binary);
    if(!in){std::cerr<<"artifact unavailable\n";return 1;}
    auto input=std::make_unique<uint8_t[]>(max+1);
    in.read(reinterpret_cast<char*>(input.get()),max+1);
    auto n=in.gcount();
    if(n<=0 || static_cast<std::size_t>(n)>max || in.bad())return 1;
    vanta_program* raw=nullptr;
    auto status=vanta_program_load(input.get(),static_cast<std::size_t>(n),&raw);
    if(status!=VANTA_OK){std::cerr<<vanta_status_message(status)<<"\n";return 1;}
    std::unique_ptr<vanta_program,decltype(&vanta_program_destroy)> p(raw,vanta_program_destroy);
    vanta_limits limits{};
    if(vanta_limits_default(&limits)!=VANTA_OK)return 1;
    limits.steps=1000;
    std::array<vanta_value,2> args{};
    args[0].type=VANTA_INT;args[0].integer=725;
    args[1].type=VANTA_INT;args[1].integer=8000;
    vanta_result* raw_result=nullptr;
    status=vanta_program_invoke(p.get(),"qualifies",9,args.data(),args.size(),&limits,&raw_result);
    if(status!=VANTA_OK){std::cerr<<vanta_status_message(status)<<"\n";return 1;}
    std::unique_ptr<vanta_result,decltype(&vanta_result_destroy)> result(raw_result,vanta_result_destroy);
    vanta_value value{};
    if(vanta_result_value(result.get(),&value)!=VANTA_OK || value.type!=VANTA_BOOL)return 1;
    std::cout<<(value.integer?"true":"false")<<"\n";
}
