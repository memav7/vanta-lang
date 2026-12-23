// Vanta v0.6 fused column filtering vs equivalent native C++ resident and
// (when starting from VPK1 bytes) materialized-int64 scans.
// Build: c++ -std=c++17 -O3 -march=native -DNDEBUG benchmarks/columnar.cpp -lz -o build/columnar
#include "../runtime/columnar.hpp"
#include <chrono>
#include <iomanip>
#include <iostream>
#include <string>
#include <sys/resource.h>

using vd::I;
using vd::ColumnSum;
using Clock=std::chrono::steady_clock;
constexpr std::size_t n=vd::MaxCount;
constexpr I low=256,high=767;
volatile I sum_sink=0;
volatile std::size_t count_sink=0;
volatile uLong crc_sink=0;

// Build the two validated packed inputs directly: no transient expanded
// vector to muddy RSS. Inputs are int16 values by construction. Separate
// PRNG states avoid correlation from interleaving LCG low-bit samples.
vd::Packed input(bool keys) {
    std::vector<vd::Octet> w;w.reserve(vd::Header+2*n);
    for(auto c:std::string("VPK1"))w.push_back(static_cast<vd::Octet>(c));
    w.push_back(2);w.push_back(0);vd::addle(w,0,2);vd::addle(w,n,4);vd::addle(w,0,4);
    std::uint32_t state=keys?471723u:19373u;
    for(std::size_t i=0;i<n;++i) {
        state=state*1664525u+1013904223u;
        const I x=keys?static_cast<I>((state>>16)%1024):static_cast<I>(state%60001)-30000;
        vd::addle(w,static_cast<std::uint64_t>(x),2);
    }
    const auto crc=vd::crc(vd::crc(0,w.data(),12),w.data()+vd::Header,w.size()-vd::Header);
    for(unsigned j=0;j<4;++j)w[12+j]=static_cast<vd::Octet>(crc>>(8*j));
    return vd::deserialize(vd::Bytes(std::move(w)));
}

// Input is validated from narrow int16 columns, or already a resident int16
// native array; no overflow possible (also true of the Vanta width-2 scan).
template<class T> ColumnSum cpp_filter(const std::vector<T>& keys,const std::vector<T>& vals) {
    vd::need(keys.size()==vals.size()&&keys.size()<=n,"reference column bounds");
    ColumnSum result;
    for(std::size_t i=0;i<keys.size();++i) {
        const bool match=keys[i]>=low&&keys[i]<=high;
        result.sum+=match?static_cast<I>(vals[i]):0;
        result.count+=match;
    }
    return result;
}
ColumnSum expand_and_filter(const vd::Packed& keys,const vd::Packed& vals) {
    vd::need(keys.width==2&&vals.width==2,"reference requires narrow columns");
    const auto k=vd::unpack(keys),v=vd::unpack(vals);
    return cpp_filter(k,v);
}

std::vector<std::int16_t> native16(const vd::Packed& p) {
    vd::need(p.width==2,"expected int16");
    std::vector<std::int16_t> out(p.count);
    for(std::size_t i=0;i<p.count;++i)
        out[i]=static_cast<std::int16_t>(vd::packed_detail::read<2>(p.payload.data()+i*2));
    return out;
}
template<class F> void bench(const char* label,const ColumnSum& expected,F f) {
    std::vector<double> durations;
    // Independent warm-up; then medians of 15 same-workload trials.
    vd::need(f()==expected,"benchmark warmup mismatch");
    for(int i=0;i<15;++i) {
        asm volatile("" ::: "memory");
        auto start=Clock::now();
        const auto result=f();
        sum_sink=result.sum;count_sink=result.count;
        const auto finish=Clock::now();
        vd::need(result==expected,"benchmark mismatch");
        durations.push_back(std::chrono::duration<double,std::milli>(finish-start).count());
    }
    std::sort(durations.begin(),durations.end());
    std::cout<<label<<" median_ms="<<std::fixed<<std::setprecision(6)<<durations[7]
             <<" sum="<<expected.sum<<" selected="<<expected.count<<"\n";
}
uLong stream_crc(const vd::ColumnBatch& b) {
    uLong result=0;
    b.writeTo([&](const vd::Octet* ptr,std::size_t len){result=vd::crc(result,ptr,len);});
    return result;
}
uLong flatten_crc(const vd::ColumnBatch& b) {
    std::vector<vd::Octet> wire;wire.reserve(b.wireSize());
    b.writeTo([&](const vd::Octet* ptr,std::size_t len){wire.insert(wire.end(),ptr,ptr+len);});
    return vd::crc(0,wire.data(),wire.size());
}
template<class F> void bench_crc(const char* label,uLong expected,F f) {
    std::vector<double> durations;
    vd::need(f()==expected,"wire warmup mismatch");
    for(int i=0;i<15;++i) {
        asm volatile("" ::: "memory");
        auto start=Clock::now();
        const auto result=f();crc_sink=result;
        const auto finish=Clock::now();
        vd::need(result==expected,"wire CRC mismatch");
        durations.push_back(std::chrono::duration<double,std::milli>(finish-start).count());
    }
    std::sort(durations.begin(),durations.end());
    std::cout<<label<<" median_ms="<<std::fixed<<std::setprecision(6)<<durations[7]
             <<" wire_crc="<<expected<<"\n";
}

int main(int argc,char** argv) {
    try {
        const auto keys=input(true),vals=input(false);
        if(argc==2) {
            // Distinct processes measure peak RSS, including creation of
            // the same compact input; no expanded control before direct run.
            const std::string mode=argv[1];
            ColumnSum result;
            if(mode=="packed")result=vd::columnarFilterSum(keys,vals,low,high);
            else if(mode=="materialized")result=expand_and_filter(keys,vals);
            else throw std::runtime_error("expected packed or materialized");
            sum_sink=result.sum;count_sink=result.count;
            struct rusage stats{};
            vd::need(getrusage(RUSAGE_SELF,&stats)==0,"RSS query failed");
            std::cout<<"mode="<<mode<<" max_rss_raw="<<stats.ru_maxrss
                     <<" sum="<<result.sum<<" selected="<<result.count<<"\n";
            return 0;
        }
        const auto k64=vd::unpack(keys),v64=vd::unpack(vals);
        const auto k16=native16(keys),v16=native16(vals);
        const auto expected=cpp_filter(k64,v64);
        std::cout<<"n="<<n<<" keys_width="<<keys.width<<" values_width="<<vals.width
                 <<" packed_wire_bytes="<<keys.frame.size+vals.frame.size
                 <<" materialized_int64_capacity_bytes="<<(k64.capacity()+v64.capacity())*sizeof(I)
                 <<" resident_int16_capacity_bytes="<<(k16.capacity()+v16.capacity())*sizeof(std::int16_t)
                 <<" fused_filter_auxiliary_payload_bytes=0\n";
        bench("Vanta 0.6 direct packed filter + sum + count",expected,[&]{
            return vd::columnarFilterSum(keys,vals,low,high);});
        bench("Vanta 0.5 unpack + equivalent C++ int64 filter",expected,[&]{
            return expand_and_filter(keys,vals);});
        bench("C++ resident int64 filter",expected,[&]{return cpp_filter(k64,v64);});
        bench("C++ resident int16 filter",expected,[&]{return cpp_filter(k16,v16);});

        // Identical CRC consumer on the same VCL1 bytes. Batch constructed
        // once before timing. Streaming avoids a contiguous staging buffer;
        // this is not a network/socket or cryptographic benchmark.
        const auto batch=vd::ColumnBatch::fromColumns(keys,vals);
        const auto expected_crc=flatten_crc(batch);
        std::cout<<"batch_wire_bytes="<<batch.wireSize()<<" stream_staging_payload_bytes=0"
                 <<" flat_staging_payload_bytes="<<batch.wireSize()<<"\n";
        bench_crc("Vanta 0.6 streamed frame + CRC",expected_crc,[&]{return stream_crc(batch);});
        bench_crc("Flat contiguous copy + CRC",expected_crc,[&]{return flatten_crc(batch);});
        return 0;
    }catch(const std::exception& e){
        std::cerr<<e.what()<<"\n";return 1;
    }
}
