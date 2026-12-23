// Native numeric-only benchmark: specialized JSON integer vector vs VPK1.
#include "../runtime/data.hpp"
#include <chrono>
#include <charconv>
#include <iostream>
#include <iomanip>
#include <random>
using Clock=std::chrono::steady_clock;
using vd::I;using vd::Bytes;
using Vec=std::vector<I>;
volatile std::uint64_t sink=0;

__attribute__((noinline)) std::string json_encode(const Vec& xs) {
    std::string out;out.reserve(xs.size()*7+2);out.push_back('[');
    bool first=true;
    for(auto x:xs){
        if(!first)out.push_back(',');first=false;
        char b[32];const auto result=std::to_chars(b,b+32,x);vd::need(result.ec==std::errc{},"integer format");
        out.append(b,result.ptr);
    }
    out.push_back(']');return out;
}
__attribute__((noinline)) Vec json_decode(const std::string&s) {
    vd::need(s.size()>=2&&s.front()=='['&&s.back()==']',"JSON list expected");
    Vec out;const char* p=s.data()+1;const char* end=s.data()+s.size()-1;
    while(p<end){
        I x=0;auto r=std::from_chars(p,end,x);
        vd::need(r.ec==std::errc{}&&r.ptr>p,"integer parse");
        out.push_back(x);p=r.ptr;
        if(p==end)break;
        vd::need(*p==','&&p+1<end,"invalid separator");++p;
    }
    return out;
}
__attribute__((noinline)) Vec materialize(const vd::Packed&p){
    return vd::unpack(p);
}
template<class F> void bench(const char* name,F f){
    f();
    std::vector<double> times;
    for(int i=0;i<9;++i){
        auto t=Clock::now();sink = sink ^ f();
        times.push_back(std::chrono::duration<double,std::milli>(Clock::now()-t).count());
    }
    std::sort(times.begin(),times.end());
    std::cout<<name<<" median_ms="<<std::fixed<<std::setprecision(6)<<times[4]<<"\n";
}
int main(){
    constexpr std::size_t n=250000;
    std::uint32_t state=15721;Vec xs;xs.reserve(n);
    for(std::size_t i=0;i<n;++i){state=state*1664525u+1013904223u;xs.push_back(static_cast<I>(state%60001)-30000);}
    auto p=vd::pack(xs);auto wire=vd::serialize(p);auto json=json_encode(xs);auto zip=vd::gzip(wire);
    vd::need(json_decode(json)==xs,"JSON verify");
    vd::need(materialize(vd::deserialize(wire))==xs,"VPK1 verify");
    auto restored=vd::gunzip(zip,wire.size);vd::need(materialize(vd::deserialize(restored))==xs,"gzip verify");
    std::cout<<"values="<<n<<" int64_payload="<<n*8<<" packed_wire="<<wire.size<<" json_wire="<<json.size()<<" gzip_wire="<<zip.size<<"\n";
    bench("JSON integer encode",[&](){auto b=json_encode(xs);return b.size()+b[1];});
    bench("VPK1 pack and serialize",[&](){auto b=vd::serialize(vd::pack(xs));return b.size+b.at(12);});
    bench("JSON integer decode to int64 vector",[&](){auto a=json_decode(json);return a.size()+a[100];});
    bench("VPK1 validate zero-copy view",[&](){auto a=vd::deserialize(wire);return a.count+vd::packedAt(a,100);});
    bench("VPK1 validate and materialize int64 vector",[&](){auto a=materialize(vd::deserialize(wire));return a.size()+a[100];});
    bench("VPK1 in-memory gzip",[&](){auto b=vd::gzip(wire);return b.size+b.at(0);});
    bench("VPK1 bounded in-memory inflate",[&](){auto b=vd::gunzip(zip,wire.size);return b.size+b.at(0);});
    std::cout<<"verified sink="<<sink<<"\n";
}
