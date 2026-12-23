// Equivalent-result, native v0.4 gzip/packed view vs v0.5 paged storage.
#include "../runtime/paged_data.hpp"
#include <chrono>
#include <iomanip>
#include <iostream>
#include <random>
using namespace vd;
using Clock=std::chrono::steady_clock;
volatile std::uint64_t bench_sink=0;
using Vec=std::vector<I>;

template<class F> void bench(const char* name,F&& task,I expected){
    need(task()==expected,"benchmark output mismatch");
    std::vector<double> timings;
    for(int r=0;r<9;++r){
        auto start=Clock::now();
        auto result=task();
        auto elapsed=std::chrono::duration<double,std::milli>(Clock::now()-start).count();
        need(result==expected,"benchmark output mismatch");
        bench_sink^=static_cast<std::uint64_t>(result);
        timings.push_back(elapsed);
    }
    std::sort(timings.begin(),timings.end());
    std::cout<<name<<" median_ms="<<std::fixed<<std::setprecision(6)<<timings[4]<<"\n";
}

int main(){
  try{
    constexpr std::size_t n=1'000'000, page=65536, hot_cache=65536;
    Vec xs;xs.reserve(n);
    // Repeated, low-entropy int16 patterns; not a claim about random payloads.
    for(std::size_t i=0;i<n;++i)xs.push_back(static_cast<I>(i%1024)-512);
    std::mt19937 rng(12345);
    Vec local_queries,random_queries;
    for(std::size_t i=0;i<2000;++i)local_queries.push_back(static_cast<I>(65536+rng()%16000));
    for(std::size_t i=0;i<128;++i)random_queries.push_back(static_cast<I>(rng()%n));
    I expected_local=0,expected_random=0,expected_scan=0;
    for(auto i:local_queries)expected_local+=xs[i];
    for(auto i:random_queries)expected_random+=xs[i];
    for(auto x:xs)expected_scan+=x;
    auto packed=pack(xs);
    auto wire=serialize(packed);
    auto zipped=gzip(wire);
    auto paged=PagedPacked(packed,page,hot_cache);
    auto eager=deserialize(gunzip(zipped,wire.size));
    auto eager_cold=[&](const Vec& q){
        auto view=deserialize(gunzip(zipped,wire.size));
        I total=0;for(auto i:q)total+=packedAt(view,i);return total;
    };
    auto eager_warm=[&](const Vec& q){
        I total=0;for(auto i:q)total+=packedAt(eager,i);return total;
    };
    auto paged_query=[&](const Vec& q){
        I total=0;for(auto i:q)total+=paged.at(i);return total;
    };
    // Retained full packed buffer, compressed representation, and paged store
    // compared independently. These are payload capacities, not process RSS;
    // metadata, allocator overhead, in-flight values and zlib workspaces excluded.
    paged.clear_cache();(void)paged.at(local_queries[0]);
    std::cout<<"values="<<n<<" width="<<packed.width<<" original_int64_bytes="<<n*8
             <<" packed_wire_bytes="<<wire.size
             <<" eager_gzip_stored_bytes="<<zipped.size
             <<" eager_gzip_stored_capacity="<<zipped.owner->capacity()
             <<" eager_inflated_capacity="<<eager.frame.owner->capacity()
             <<" paged_stored_bytes="<<paged.stored_payload_bytes()
             <<" paged_stored_capacity="<<paged.stored_capacity_bytes()
             <<" paged_hot_capacity="<<paged.cached_payload_bytes()
             <<" paged_pages="<<paged.page_count()<<" compressed_pages="<<paged.compressed_pages()
             <<" page_size="<<page<<" cache_budget="<<hot_cache<<"\n";
    bench("v0.4 cold full inflate+validate+2000 local lookups",[&]{return eager_cold(local_queries);},expected_local);
    bench("v0.5 cold paged 2000 local lookups",[&]{paged.clear_cache();return paged_query(local_queries);},expected_local);
    bench("v0.4 warm packed 2000 local lookups",[&]{return eager_warm(local_queries);},expected_local);
    bench("v0.5 warm cached 2000 local lookups",[&]{return paged_query(local_queries);},expected_local);
    bench("v0.4 cold full inflate+validate+128 dispersed lookups",[&]{return eager_cold(random_queries);},expected_random);
    bench("v0.5 cold paged 128 dispersed lookups",[&]{paged.clear_cache();return paged_query(random_queries);},expected_random);
    bench("v0.4 cold full inflate+validate+materialize+sum",[&]{
        auto view=deserialize(gunzip(zipped,wire.size));
        auto tmp=unpack(view);I total=0;for(auto x:tmp)total+=x;return total;
    },expected_scan);
    bench("v0.5 cold page-at-a-time scan+sum",[&]{
        paged.clear_cache();I total=0;paged.for_each([&](I x){total+=x;});return total;
    },expected_scan);
    // Decode same gzip member and calculate identical CRC: eager output buffer
    // versus callback-only incremental decode (64KiB stack output chunk).
    auto expected_crc=static_cast<I>(crc(0,wire.data(),wire.size));
    bench("v0.4 eager gzip inflate+CRC",[&]{
        auto raw=gunzip(zipped,wire.size);return static_cast<I>(crc(0,raw.data(),raw.size));
    },expected_crc);
    bench("v0.5 streaming gzip inflate+CRC",[&]{
        uLong value=0;
        GzipStream decoder(true,[&](const Octet* out,std::size_t count){
            value=crc(value,out,count);
        },zipped.size,wire.size);
        for(std::size_t i=0;i<zipped.size;i+=4096)
            decoder.push(zipped.slice(i,std::min<std::size_t>(4096,zipped.size-i)));
        decoder.finish();return static_cast<I>(value);
    },expected_crc);
    // Verify benchmark's local and dispersed lookup groups touched equivalent
    // indexes, not a comparison with unrelated workloads.
    std::cout<<"verified_sink="<<bench_sink<<" local_queries="<<local_queries.size()
             <<" dispersed_queries="<<random_queries.size()<<" scan_values="<<xs.size()<<"\n";
  }catch(const std::exception&e){std::cerr<<e.what()<<"\n";return 1;}
}
