#pragma once
#include "simd.hpp"
#include "work_pool.hpp"
#include <array>
namespace vd {
// Cache-sized, disjoint contiguous lease blocks. Parallelize only when the
// maximum absolute prefix sum is provably in signed 64-bit range.
inline I packedParallelDot(const Packed&a,const Packed&b,WorkPool&pool){
    simd_detail::check_pair(a,b);
    if(a.width>2||b.width>2||a.count<262144||pool.workers()==1)
        return packedDot(a,b);
    constexpr std::size_t rows_per_block=32768;
    constexpr std::size_t max_blocks=(MaxCount+rows_per_block-1)/rows_per_block;
    const auto blocks=(a.count+rows_per_block-1)/rows_per_block;
    std::array<I,max_blocks> partial{};
    pool.run(blocks,[&](std::size_t i){
        auto pos=i*rows_per_block;
        auto n=std::min(rows_per_block,a.count-pos);
        // Borrow immutable subviews of the actual payload. No new arrays,
        // no serialization: frame is an empty view of existing owner.
        const Packed x{a.payload.slice(pos*a.width,n*a.width),a.payload.slice(0,0),n,a.width};
        const Packed y{b.payload.slice(pos*b.width,n*b.width),b.payload.slice(0,0),n,b.width};
        partial[i]=packedDot(x,y);
    });
    I total=0;for(std::size_t i=0;i<blocks;++i)total+=partial[i];
    return total;
}
inline I packedParallelDot(const Packed&a,const Packed&b){
    simd_detail::check_pair(a,b);
    // Do not create workers for small or wide workloads.
    if(a.width>2||b.width>2||a.count<262144)return packedDot(a,b);
    return packedParallelDot(a,b,defaultWorkPool());
}
}
