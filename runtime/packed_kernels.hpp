#pragma once
// Vanta v0.5 compact integer reduction kernels. Input is a validated immutable
// packed view, never a type-punned or alignment-dependent native pointer.
#include "data.hpp"

namespace vd {
namespace packed_detail {
inline void check_extent(const Packed& p) {
    need(p.width==1||p.width==2||p.width==4||p.width==8,"invalid packed width");
    need(p.count<=MaxCount && p.payload.size==p.count*p.width
         && p.payload.owner && p.payload.offset<=p.payload.owner->size()
         && p.payload.size<=p.payload.owner->size()-p.payload.offset,
         "invalid packed extent");
}

template<unsigned W> inline I read(const Octet* data) {
    static_assert(W==1||W==2||W==4||W==8,"unsupported width");
    std::uint64_t u=0;
    for(unsigned j=0;j<W;++j)u|=std::uint64_t(data[j])<<(8*j);
    if constexpr(W<8) {
        constexpr auto sign=std::uint64_t(1)<<(8*W-1);
        // All operands of this subtraction fit int64_t for W <= 4.
        return static_cast<I>(u^sign)-static_cast<I>(sign);
    } else {
        constexpr auto sign=std::uint64_t(1)<<63;
        return (u&sign)?-1-static_cast<I>(~u):static_cast<I>(u);
    }
}

inline I checked_add(I a,I b) {
    I r;
    need(!__builtin_add_overflow(a,b,&r),"integer overflow");
    return r;
}
inline I checked_square(I a) {
    I r;
    need(!__builtin_mul_overflow(a,a,&r),"integer overflow");
    return r;
}

template<unsigned W> inline I sum(const Octet* data,std::size_t count) {
    I total=0;
    // count <= MaxCount: even 1M signed int32s cannot overflow int64.
    // For narrow elements the loop is deliberately free of branches and
    // allocation so an optimizing compiler can emit vector instructions.
    for(std::size_t i=0;i<count;++i) {
        const I x=read<W>(data+i*W);
        if constexpr(W<8) total+=x;
        else total=checked_add(total,x);
    }
    return total;
}

template<unsigned W> inline I sum_squares(const Octet* data,std::size_t count) {
    I total=0;
    if constexpr(W<=2) {
        // 1M * 32768^2 < INT64_MAX, including all partial sums.
        for(std::size_t i=0;i<count;++i) {
            const I x=read<W>(data+i*W);
            total+=x*x;
        }
    } else {
        // Each term must be representable, and all intermediate additions
        // are checked. Do not allow overflow followed by cancellation.
        for(std::size_t i=0;i<count;++i) {
            const I x=read<W>(data+i*W);
            if constexpr(W==4) total=checked_add(total,x*x);
            else total=checked_add(total,checked_square(x));
        }
    }
    return total;
}
} // namespace packed_detail

inline I packedSum(const Packed& p) {
    packed_detail::check_extent(p);
    const auto* d=p.payload.data();
    switch(p.width) {
        case 1:return packed_detail::sum<1>(d,p.count);
        case 2:return packed_detail::sum<2>(d,p.count);
        case 4:return packed_detail::sum<4>(d,p.count);
        default:return packed_detail::sum<8>(d,p.count);
    }
}

inline I packedSumSquares(const Packed& p) {
    packed_detail::check_extent(p);
    const auto* d=p.payload.data();
    switch(p.width) {
        case 1:return packed_detail::sum_squares<1>(d,p.count);
        case 2:return packed_detail::sum_squares<2>(d,p.count);
        case 4:return packed_detail::sum_squares<4>(d,p.count);
        default:return packed_detail::sum_squares<8>(d,p.count);
    }
}
} // namespace vd
