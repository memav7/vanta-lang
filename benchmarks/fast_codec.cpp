// Vanta v0.6 native codec comparison. Both codecs use level 3,
// independently decode and validate the same payload. Level numbers are
// codec-local; do not assume equal CPU effort or compression ratios.
#include "../runtime/fast_codec.hpp"
#include <chrono>
#include <iomanip>
#include <iostream>
#include <random>
#include <string>
#include <sys/resource.h>

using namespace vd;
using Clock=std::chrono::steady_clock;
constexpr std::size_t PayloadSize=4*1024*1024;
constexpr int Trials=11;

static Bytes generate(bool random){
    std::vector<Octet> payload;
    payload.reserve(PayloadSize);
    if(random){
        std::mt19937 gen(0x6174);
        for(std::size_t i=0;i<PayloadSize;++i)payload.push_back(static_cast<Octet>(gen()));
    }else{
        // Synthetic event-like records, with intentionally repetitive fields.
        for(std::size_t i=0;payload.size()<PayloadSize;++i){
            const std::string record="{\"event\":\"transaction\",\"user\":"+std::to_string(i%4096)+
                ",\"merchant\":"+std::to_string((i/17)%256)+
                ",\"amount\":"+std::to_string((i*13)%10000)+
                ",\"currency\":\"INR\",\"status\":\"accepted\"}\n";
            auto n=std::min(record.size(),PayloadSize-payload.size());
            payload.insert(payload.end(),record.begin(),record.begin()+static_cast<std::ptrdiff_t>(n));
        }
    }
    return Bytes(std::move(payload));
}
static void verify(const Bytes& a,const Bytes& b){
    if(a.size!=b.size||(a.size&&!std::equal(a.data(),a.data()+a.size,b.data())))
        throw std::runtime_error("codec benchmark output mismatch");
}
static Bytes compress(const Bytes& input,bool zstd){return zstd?zstdCompress(input,3):gzip(input,3);}
static Bytes decompress(const Bytes& input,std::size_t size,bool zstd){return zstd?zstdDecompress(input,static_cast<I>(size)):gunzip(input,static_cast<I>(size));}
static double median(std::vector<double> values){std::sort(values.begin(),values.end());return values[values.size()/2];}
static std::size_t peakRSS(){
    rusage usage{};
    if(getrusage(RUSAGE_SELF,&usage)!=0)throw std::runtime_error("getrusage failed");
#if defined(__APPLE__)
    return static_cast<std::size_t>(usage.ru_maxrss);
#else
    return static_cast<std::size_t>(usage.ru_maxrss)*1024;
#endif
}
static void stats(const char* kind,const char* codec,const Bytes& input,const Bytes& compressed,
                  const std::vector<double>& c,const std::vector<double>& d){
    const double cm=median(c),dm=median(d),mib=input.size/1048576.0;
    std::cout<<kind<<","<<codec<<","<<input.size<<","<<compressed.size<<","<<compressed.owner->capacity()
             <<","<<cm<<","<<dm<<","<<(1000*mib/cm)<<","<<(1000*mib/dm)<<"\n";
}
int main(int argc,char** argv){
    try{
        if(argc==3){
            // Separate process comparison; includes input construction,
            // codec contexts, compressed & decoded data, allocator behavior.
            const std::string codec=argv[1],kind=argv[2];
            if((codec!="gzip"&&codec!="zstd")||(kind!="events"&&kind!="random"))return 2;
            const bool zstd=codec=="zstd";const auto input=generate(kind=="random");
            const auto c=compress(input,zstd),d=decompress(c,input.size,zstd);
            verify(input,d);
            std::cout<<"{\"codec\":\""<<codec<<"\",\"payload\":\""<<kind<<"\",\"peak_rss_bytes\":"<<peakRSS()
                <<",\"input_bytes\":"<<input.size<<",\"compressed_bytes\":"<<c.size<<",\"compressed_capacity_bytes\":"<<c.owner->capacity()<<"}\n";
            return 0;
        }
        if(argc!=1)return 2;
        std::cout<<"# libzstd "<<ZSTD_versionString()<<"; zlib "<<zlibVersion()<<"; 11 median trials (alternating order)\n";
        std::cout<<"payload,codec,input_bytes,compressed_bytes,compressed_capacity_bytes,compress_median_ms,decompress_median_ms,compress_mib_s,decompress_mib_s\n";
        std::cout<<std::fixed<<std::setprecision(6);
        for(const bool random:{false,true}){
            const auto input=generate(random);
            const std::array<Bytes,2> encoded{compress(input,false),compress(input,true)};
            // Warm both, validate every measured result, timing only the operation.
            for(int i=0;i<2;++i)verify(input,decompress(encoded[i],input.size,i==1));
            std::array<std::vector<double>,2> c,d;
            for(int n=0;n<Trials;++n){
                for(int j=0;j<2;++j){
                    const int i=(n+j)%2;const bool zstd=i==1;
                    auto start=Clock::now();
                    auto result=compress(input,zstd);
                    auto end=Clock::now();
                    c[i].push_back(std::chrono::duration<double,std::milli>(end-start).count());
                    verify(encoded[i],result);
                    start=Clock::now();
                    auto output=decompress(encoded[i],input.size,zstd);
                    end=Clock::now();
                    d[i].push_back(std::chrono::duration<double,std::milli>(end-start).count());
                    verify(input,output);
                }
            }
            for(int i=0;i<2;++i)stats(random?"random":"events",i?"zstd":"gzip",input,encoded[i],c[i],d[i]);
        }
    }catch(const std::exception& e){std::cerr<<"codec benchmark failure: "<<e.what()<<"\n";return 1;}
}
