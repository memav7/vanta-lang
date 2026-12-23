// Compile: c++ -std=c++17 -O3 -DNDEBUG -march=native benchmarks/memory_arena.cpp -o build/memory-arena
// Run separately per mode so max RSS is not inherited from the other workload.
#include "../runtime/memory.hpp"
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <memory_resource>
#include <string>
#include <vector>
#include <sys/resource.h>
using Row=std::pmr::vector<std::uint8_t>;
using Rows=std::pmr::vector<Row>;

constexpr std::size_t rows=250000;
constexpr int rounds=9;
std::size_t width(std::size_t i) { return 17 + i%23; }

std::uint64_t batch(std::pmr::memory_resource* resource) {
    Rows data(resource);
    data.reserve(rows);
    for (std::size_t i=0;i<rows;++i) {
        data.emplace_back();
        auto& row=data.back();
        row.resize(width(i));
        for (std::size_t j=0;j<row.size();++j)
            row[j]=static_cast<std::uint8_t>((i*31+j*17)^0xA5u);
    }
    std::uint64_t checksum=0;
    for (const auto& row:data)
        for (auto b:row) checksum+=b;
    return checksum;
}
int main(int argc,char** argv) {
    if(argc!=2) return 2;
    std::string mode=argv[1];
    if(mode!="heap"&&mode!="arena"&&mode!="std-arena") return 2;
    std::size_t payload=0;
    std::uint64_t expected=0;
    for(std::size_t i=0;i<rows;++i) {
        payload+=width(i);
        for(std::size_t j=0;j<width(i);++j)
            expected+=static_cast<std::uint8_t>((i*31+j*17)^0xA5u);
    }
    const auto requests=payload+rows*sizeof(Row);
    std::unique_ptr<vam::ScratchArena> arena;
    if(mode=="arena") arena=std::make_unique<vam::ScratchArena>(requests+alignof(std::max_align_t));
    std::unique_ptr<std::byte[]> std_buffer;
    std::unique_ptr<std::pmr::monotonic_buffer_resource> standard;
    if(mode=="std-arena") {
        std_buffer.reset(new std::byte[requests+alignof(std::max_align_t)]);
        standard=std::make_unique<std::pmr::monotonic_buffer_resource>(
            std_buffer.get(),requests+alignof(std::max_align_t),std::pmr::null_memory_resource());
    }
    std::pmr::memory_resource* resource=std::pmr::new_delete_resource();
    if(arena)resource=arena.get();
    if(standard)resource=standard.get();
    std::vector<double> elapsed;
    for (int i=-2;i<rounds;++i) {
        auto start=std::chrono::steady_clock::now();
        auto actual=batch(resource);
        if(actual!=expected) { std::cerr<<"checksum mismatch\n";return 1; }
        if(arena) arena->reset();
        if(standard)standard->release();
        auto finish=std::chrono::steady_clock::now();
        if(i>=0)elapsed.push_back(std::chrono::duration<double,std::milli>(finish-start).count());
    }
    std::sort(elapsed.begin(), elapsed.end());
    rusage r{};if(getrusage(RUSAGE_SELF,&r)!=0) return 1;
#if defined(__APPLE__)
    const auto rss=static_cast<std::uint64_t>(r.ru_maxrss);
#else
    const auto rss=static_cast<std::uint64_t>(r.ru_maxrss)*1024u;
#endif
    std::cout<<"{\"mode\":\""<<mode<<"\",\"rows\":"<<rows
        <<",\"rounds\":"<<rounds<<",\"payload_bytes\":"<<payload
        <<",\"descriptor_bytes\":"<<rows*sizeof(Row)
        <<",\"requested_bytes\":"<<requests
        <<",\"allocation_requests_per_batch\":"<<rows+1
        <<",\"peak_rss_bytes\":"<<rss
        <<",\"median_ms\":"<<elapsed[elapsed.size()/2]
        <<",\"min_ms\":"<<elapsed.front()
        <<",\"checksum\":"<<expected;
    if(standard)std::cout<<",\"arena_capacity_bytes\":"<<requests+alignof(std::max_align_t);
    if(arena) std::cout<<",\"arena_capacity_bytes\":"<<arena->capacity()
        <<",\"arena_peak_used_bytes\":"<<arena->peak_used()
        <<",\"arena_allocation_requests_total\":"<<arena->allocations();
    std::cout<<"}\n";
}
