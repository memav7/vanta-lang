#pragma once
// Vanta v0.7: explicit SIMD over validated immutable VPK1 packed integers.
// No extra expanded array, no unaligned pointer dereferences. For narrow
// values the maximum absolute prefix sum/dot product is provably <= INT64_MAX;
// for wide values, input-order checked arithmetic is retained.
#include "packed_kernels.hpp"
#include <cstring>
#include <type_traits>
#if !defined(VANTA_DISABLE_SIMD) && (defined(__x86_64__) || defined(__i386__)) && (defined(__GNUC__) || defined(__clang__))
#  define VANTA_X86_SIMD 1
#  include <immintrin.h>
#endif
#if !defined(VANTA_DISABLE_SIMD) && defined(__aarch64__) && defined(__ARM_NEON) && !defined(__AARCH64EB__)
#  define VANTA_ARM_SIMD 1
#  include <arm_neon.h>
#endif

namespace vd {
namespace simd_detail {
enum class Backend { Scalar, Avx2, Avx512, Neon };
inline Backend backend() noexcept {
    // GCC/Clang CPU builtins account for CPU support and OS extended-state
    // enablement. Default compilation needs no -mavx/-march=native flag.
    static const Backend selected=[]() noexcept {
#if defined(VANTA_X86_SIMD)
        __builtin_cpu_init();
        if(__builtin_cpu_supports("avx512f") && __builtin_cpu_supports("avx512bw") &&
           __builtin_cpu_supports("avx512dq") && __builtin_cpu_supports("avx2"))return Backend::Avx512;
        if(__builtin_cpu_supports("avx2"))return Backend::Avx2;
#elif defined(VANTA_ARM_SIMD)
        // Advanced SIMD is mandatory for conventional AArch64 targets;
        // use it only if the compiler target explicitly enables it.
        return Backend::Neon;
#endif
        return Backend::Scalar;
    }();
    return selected;
}
inline const char* backend_name(Backend b) noexcept {
    switch(b){
        case Backend::Avx2:return "avx2";
        case Backend::Avx512:return "avx512";
        case Backend::Neon:return "neon";
        default:return "scalar";
    }
}
inline void check_pair(const Packed& a,const Packed& b) {
    packed_detail::check_extent(a);packed_detail::check_extent(b);
    need(a.count==b.count,"packed vector length mismatch");
}
inline I checked_mul(I a,I b){
    I r;need(!__builtin_mul_overflow(a,b,&r),"integer overflow");return r;
}
template<unsigned W,unsigned V>
inline I scalar_dot(const Octet* a,const Octet* b,std::size_t n) {
    I total=0;
    for(std::size_t i=0;i<n;++i) {
        const I x=packed_detail::read<W>(a+i*W),y=packed_detail::read<V>(b+i*V);
        if constexpr(W<=2 && V<=2) total+=x*y;
        else total=packed_detail::checked_add(total,checked_mul(x,y));
    }
    return total;
}
template<unsigned W>
inline I scalar_dot_rhs(const Packed& a,const Packed& b) {
    const auto* x=a.payload.data();const auto* y=b.payload.data();
    switch(b.width) {
        case 1:return scalar_dot<W,1>(x,y,a.count);
        case 2:return scalar_dot<W,2>(x,y,a.count);
        case 4:return scalar_dot<W,4>(x,y,a.count);
        default:return scalar_dot<W,8>(x,y,a.count);
    }
}
inline I scalar_dot_valid(const Packed& a,const Packed& b) {
    switch(a.width){
        case 1:return scalar_dot_rhs<1>(a,b);
        case 2:return scalar_dot_rhs<2>(a,b);
        case 4:return scalar_dot_rhs<4>(a,b);
        default:return scalar_dot_rhs<8>(a,b);
    }
}

// Two-pass elementwise addition: first certify all signed operations and
// select the smallest representable output width, then write the frame
// directly. No int64 expansion or intermediate result array.
template<unsigned W,unsigned V>
inline unsigned add_width(const Octet* a,const Octet* b,std::size_t n){
    I lo=0,hi=0;
    for(std::size_t i=0;i<n;++i){
        const I x=packed_detail::read<W>(a+i*W),y=packed_detail::read<V>(b+i*V);
        const I z=(W==8||V==8)?packed_detail::checked_add(x,y):x+y;
        lo=std::min(lo,z);hi=std::max(hi,z);
    }
    return width_for(lo,hi);
}
template<unsigned W,unsigned V>
inline void add_scalar(const Octet* a,const Octet* b,Octet* out,std::size_t n,unsigned width){
    for(std::size_t i=0;i<n;++i){
        const I x=packed_detail::read<W>(a+i*W),y=packed_detail::read<V>(b+i*V);
        const I z=(W==8||V==8)?packed_detail::checked_add(x,y):x+y;
        for(unsigned k=0;k<width;++k)out[i*width+k]=static_cast<Octet>(static_cast<std::uint64_t>(z)>>(8*k));
    }
}
template<class F> decltype(auto) dispatch(unsigned width,F&& fn){
    switch(width){
        case 1:return fn(std::integral_constant<unsigned,1>{});
        case 2:return fn(std::integral_constant<unsigned,2>{});
        case 4:return fn(std::integral_constant<unsigned,4>{});
        default:return fn(std::integral_constant<unsigned,8>{});
    }
}


#if defined(VANTA_X86_SIMD)
#define VD_AVX2 __attribute__((target("avx2")))
#define VD_AVX512 __attribute__((target("avx512f,avx512bw,avx512dq,avx2")))
// Widen signed i32 pair sums/products to i64. PMADDWD's single overflow
// case (-32768*-32768 twice) has wrapped value INT32_MIN. A valid
// negative pair cannot equal INT32_MIN (minimum is -2147418112), so
// correcting exactly those lanes by +2^32 is lossless.
template<bool Correct>
VD_AVX2 inline __m256i widen2(__m128i x) {
    auto q=_mm256_cvtepi32_epi64(x);
    if constexpr(Correct) {
        auto mask=_mm256_cmpeq_epi64(q,_mm256_set1_epi64x(INT32_MIN));
        q=_mm256_add_epi64(q,_mm256_and_si256(mask,_mm256_set1_epi64x(1LL<<32)));
    }
    return q;
}
template<bool Correct>
VD_AVX2 inline __m256i accumulate2(__m256i total,__m256i x) {
    return _mm256_add_epi64(total,_mm256_add_epi64(
        widen2<Correct>(_mm256_castsi256_si128(x)),
        widen2<Correct>(_mm256_extracti128_si256(x,1))));
}
VD_AVX2 inline I horizontal2(__m256i total) {
    // Reduce in registers. Taking the address of a target-specific vector
    // parameter can trigger misaligned vector spills in instrumented builds.
    const auto pair=_mm_add_epi64(_mm256_castsi256_si128(total),
                                  _mm256_extracti128_si256(total,1));
    return _mm_cvtsi128_si64(_mm_add_epi64(pair,_mm_srli_si128(pair,8)));
}
template<unsigned W>
VD_AVX2 inline I sum2(const Octet* d,std::size_t n) {
    constexpr std::size_t block=32/W;
    __m256i total=_mm256_setzero_si256(),ones=_mm256_set1_epi16(1);
    std::size_t i=0;
    for(;n-i>=block;i+=block){
        const auto x=_mm256_loadu_si256(reinterpret_cast<const __m256i_u*>(d+i*W));
        if constexpr(W==1){
            auto lo=_mm256_cvtepi8_epi16(_mm256_castsi256_si128(x));
            auto hi=_mm256_cvtepi8_epi16(_mm256_extracti128_si256(x,1));
            total=accumulate2<false>(total,_mm256_madd_epi16(lo,ones));
            total=accumulate2<false>(total,_mm256_madd_epi16(hi,ones));
        }else if constexpr(W==2) total=accumulate2<false>(total,_mm256_madd_epi16(x,ones));
        else total=accumulate2<false>(total,x);
    }
    I sum=horizontal2(total);
    for(;i<n;++i)sum+=packed_detail::read<W>(d+i*W);
    return sum;
}
template<unsigned W>
VD_AVX2 inline I dot2(const Octet* a,const Octet* b,std::size_t n) {
    constexpr std::size_t block=32/W;
    __m256i total=_mm256_setzero_si256();
    std::size_t i=0;
    for(;n-i>=block;i+=block){
        const auto x=_mm256_loadu_si256(reinterpret_cast<const __m256i_u*>(a+i*W));
        const auto y=_mm256_loadu_si256(reinterpret_cast<const __m256i_u*>(b+i*W));
        if constexpr(W==1){
            auto xl=_mm256_cvtepi8_epi16(_mm256_castsi256_si128(x));
            auto xh=_mm256_cvtepi8_epi16(_mm256_extracti128_si256(x,1));
            auto yl=_mm256_cvtepi8_epi16(_mm256_castsi256_si128(y));
            auto yh=_mm256_cvtepi8_epi16(_mm256_extracti128_si256(y,1));
            total=accumulate2<false>(total,_mm256_madd_epi16(xl,yl));
            total=accumulate2<false>(total,_mm256_madd_epi16(xh,yh));
        }else total=accumulate2<true>(total,_mm256_madd_epi16(x,y));
    }
    I sum=horizontal2(total);
    for(;i<n;++i)sum+=packed_detail::read<W>(a+i*W)*packed_detail::read<W>(b+i*W);
    return sum;
}
template<bool Correct>
VD_AVX512 inline __m512i widen512(__m256i x) {
    auto q=_mm512_cvtepi32_epi64(x);
    if constexpr(Correct) {
        auto mask=_mm512_cmpeq_epi64_mask(q,_mm512_set1_epi64(INT32_MIN));
        q=_mm512_mask_add_epi64(q,mask,q,_mm512_set1_epi64(1LL<<32));
    }
    return q;
}
template<bool Correct>
VD_AVX512 inline __m512i accumulate512(__m512i total,__m512i x) {
    return _mm512_add_epi64(total,_mm512_add_epi64(
        widen512<Correct>(_mm512_castsi512_si256(x)),
        widen512<Correct>(_mm512_extracti64x4_epi64(x,1))));
}
VD_AVX512 inline I horizontal512(__m512i total) {
    return horizontal2(_mm256_add_epi64(_mm512_castsi512_si256(total),
                                       _mm512_extracti64x4_epi64(total,1)));
}
template<unsigned W>
VD_AVX512 inline I sum512(const Octet* d,std::size_t n) {
    constexpr std::size_t block=64/W;
    __m512i total=_mm512_setzero_si512(),ones=_mm512_set1_epi16(1);
    std::size_t i=0;
    for(;n-i>=block;i+=block){
        const auto x=_mm512_loadu_si512(d+i*W);
        if constexpr(W==1){
            auto lo=_mm512_cvtepi8_epi16(_mm512_castsi512_si256(x));
            auto hi=_mm512_cvtepi8_epi16(_mm512_extracti64x4_epi64(x,1));
            total=accumulate512<false>(total,_mm512_madd_epi16(lo,ones));
            total=accumulate512<false>(total,_mm512_madd_epi16(hi,ones));
        }else if constexpr(W==2)total=accumulate512<false>(total,_mm512_madd_epi16(x,ones));
        else total=accumulate512<false>(total,x);
    }
    I sum=horizontal512(total);
    for(;i<n;++i)sum+=packed_detail::read<W>(d+i*W);
    return sum;
}
template<unsigned W>
VD_AVX512 inline I dot512(const Octet* a,const Octet* b,std::size_t n) {
    constexpr std::size_t block=64/W;
    __m512i total=_mm512_setzero_si512();
    std::size_t i=0;
    for(;n-i>=block;i+=block){
        const auto x=_mm512_loadu_si512(a+i*W);
        const auto y=_mm512_loadu_si512(b+i*W);
        if constexpr(W==1){
            auto xl=_mm512_cvtepi8_epi16(_mm512_castsi512_si256(x));
            auto xh=_mm512_cvtepi8_epi16(_mm512_extracti64x4_epi64(x,1));
            auto yl=_mm512_cvtepi8_epi16(_mm512_castsi512_si256(y));
            auto yh=_mm512_cvtepi8_epi16(_mm512_extracti64x4_epi64(y,1));
            total=accumulate512<false>(total,_mm512_madd_epi16(xl,yl));
            total=accumulate512<false>(total,_mm512_madd_epi16(xh,yh));
        }else total=accumulate512<true>(total,_mm512_madd_epi16(x,y));
    }
    I sum=horizontal512(total);
    for(;i<n;++i)sum+=packed_detail::read<W>(a+i*W)*packed_detail::read<W>(b+i*W);
    return sum;
}
// The range scan establishes that every result fits the chosen signed
// output width. Modular SIMD adds therefore preserve exact mathematical
// values even for int64 lanes. Widening sign-extension precedes addition.
template<unsigned W>
VD_AVX2 inline std::size_t write_add2(const Octet* a,const Octet* b,Octet* out,std::size_t n,unsigned width){
    if(width!=W && width!=2*W)return 0;
    constexpr std::size_t block=32/W;
    std::size_t i=0;
    for(;n-i>=block;i+=block){
        const auto x=_mm256_loadu_si256(reinterpret_cast<const __m256i_u*>(a+i*W));
        const auto y=_mm256_loadu_si256(reinterpret_cast<const __m256i_u*>(b+i*W));
        __m256i z;
        if(width==W){
            if constexpr(W==1)z=_mm256_add_epi8(x,y);
            else if constexpr(W==2)z=_mm256_add_epi16(x,y);
            else if constexpr(W==4)z=_mm256_add_epi32(x,y);
            else z=_mm256_add_epi64(x,y);
            _mm256_storeu_si256(reinterpret_cast<__m256i_u*>(out+i*width),z);
        }else{
            if constexpr(W<=4){
                auto xl=_mm256_castsi256_si128(x),xh=_mm256_extracti128_si256(x,1);
                auto yl=_mm256_castsi256_si128(y),yh=_mm256_extracti128_si256(y,1);
                __m256i zl,zh;
                if constexpr(W==1){
                    zl=_mm256_add_epi16(_mm256_cvtepi8_epi16(xl),_mm256_cvtepi8_epi16(yl));
                    zh=_mm256_add_epi16(_mm256_cvtepi8_epi16(xh),_mm256_cvtepi8_epi16(yh));
                }else if constexpr(W==2){
                    zl=_mm256_add_epi32(_mm256_cvtepi16_epi32(xl),_mm256_cvtepi16_epi32(yl));
                    zh=_mm256_add_epi32(_mm256_cvtepi16_epi32(xh),_mm256_cvtepi16_epi32(yh));
                }else{
                    zl=_mm256_add_epi64(_mm256_cvtepi32_epi64(xl),_mm256_cvtepi32_epi64(yl));
                    zh=_mm256_add_epi64(_mm256_cvtepi32_epi64(xh),_mm256_cvtepi32_epi64(yh));
                }
                _mm256_storeu_si256(reinterpret_cast<__m256i_u*>(out+i*width),zl);
                _mm256_storeu_si256(reinterpret_cast<__m256i_u*>(out+i*width+32),zh);
            }else return i; // output width 16 is not supported
        }
    }
    return i;
}

#undef VD_AVX2
#undef VD_AVX512
#endif

#if defined(VANTA_ARM_SIMD)
template<unsigned W>
inline I sum_neon(const Octet* d,std::size_t n) {
    constexpr std::size_t block=16/W;
    I total=0;
    std::size_t i=0;
    for(;n-i>=block;i+=block) {
        auto bytes=vld1q_u8(d+i*W);
        if constexpr(W==1)total+=vaddlvq_s8(vreinterpretq_s8_u8(bytes));
        else if constexpr(W==2)total+=vaddlvq_s16(vreinterpretq_s16_u8(bytes));
        else total+=vaddlvq_s32(vreinterpretq_s32_u8(bytes));
    }
    for(;i<n;++i)total+=packed_detail::read<W>(d+i*W);
    return total;
}
template<unsigned W>
inline I dot_neon(const Octet* a,const Octet* b,std::size_t n) {
    constexpr std::size_t block=16/W;
    I total=0;
    std::size_t i=0;
    for(;n-i>=block;i+=block) {
        auto x=vld1q_u8(a+i*W),y=vld1q_u8(b+i*W);
        if constexpr(W==1) {
            auto u=vreinterpretq_s8_u8(x),v=vreinterpretq_s8_u8(y);
            total+=vaddlvq_s16(vmull_s8(vget_low_s8(u),vget_low_s8(v)));
            total+=vaddlvq_s16(vmull_s8(vget_high_s8(u),vget_high_s8(v)));
        }else{
            auto u=vreinterpretq_s16_u8(x),v=vreinterpretq_s16_u8(y);
            total+=vaddlvq_s32(vmull_s16(vget_low_s16(u),vget_low_s16(v)));
            total+=vaddlvq_s32(vmull_s16(vget_high_s16(u),vget_high_s16(v)));
        }
    }
    for(;i<n;++i)total+=packed_detail::read<W>(a+i*W)*packed_detail::read<W>(b+i*W);
    return total;
}
template<unsigned W>
inline std::size_t write_add_neon(const Octet* a,const Octet* b,Octet* out,std::size_t n,unsigned width){
    if(width!=W && width!=2*W)return 0;
    constexpr std::size_t block=16/W;
    std::size_t i=0;
    for(;n-i>=block;i+=block){
        auto x=vld1q_u8(a+i*W),y=vld1q_u8(b+i*W);
        if(width==W){
            uint8x16_t z;
            if constexpr(W==1)z=vaddq_u8(x,y);
            else if constexpr(W==2)z=vreinterpretq_u8_u16(vaddq_u16(vreinterpretq_u16_u8(x),vreinterpretq_u16_u8(y)));
            else if constexpr(W==4)z=vreinterpretq_u8_u32(vaddq_u32(vreinterpretq_u32_u8(x),vreinterpretq_u32_u8(y)));
            else z=vreinterpretq_u8_u64(vaddq_u64(vreinterpretq_u64_u8(x),vreinterpretq_u64_u8(y)));
            vst1q_u8(out+i*width,z);
        }else if constexpr(W<=4){
            uint8x16_t zl,zh;
            if constexpr(W==1){
                auto u=vreinterpretq_s8_u8(x),v=vreinterpretq_s8_u8(y);
                zl=vreinterpretq_u8_s16(vaddq_s16(vmovl_s8(vget_low_s8(u)),vmovl_s8(vget_low_s8(v))));
                zh=vreinterpretq_u8_s16(vaddq_s16(vmovl_s8(vget_high_s8(u)),vmovl_s8(vget_high_s8(v))));
            }else if constexpr(W==2){
                auto u=vreinterpretq_s16_u8(x),v=vreinterpretq_s16_u8(y);
                zl=vreinterpretq_u8_s32(vaddq_s32(vmovl_s16(vget_low_s16(u)),vmovl_s16(vget_low_s16(v))));
                zh=vreinterpretq_u8_s32(vaddq_s32(vmovl_s16(vget_high_s16(u)),vmovl_s16(vget_high_s16(v))));
            }else{
                auto u=vreinterpretq_s32_u8(x),v=vreinterpretq_s32_u8(y);
                zl=vreinterpretq_u8_s64(vaddq_s64(vmovl_s32(vget_low_s32(u)),vmovl_s32(vget_low_s32(v))));
                zh=vreinterpretq_u8_s64(vaddq_s64(vmovl_s32(vget_high_s32(u)),vmovl_s32(vget_high_s32(v))));
            }
            vst1q_u8(out+i*width,zl);vst1q_u8(out+i*width+16,zh);
        }else return i;
    }
    return i;
}

#endif

} // namespace simd_detail

inline const char* simdBackend() noexcept {return simd_detail::backend_name(simd_detail::backend());}
inline I packedDotScalar(const Packed& a,const Packed& b) {
    simd_detail::check_pair(a,b);return simd_detail::scalar_dot_valid(a,b);
}
inline I packedVectorSum(const Packed& p){
    packed_detail::check_extent(p);
    [[maybe_unused]] const auto* d=p.payload.data();
    [[maybe_unused]] const auto n=p.count;
#if defined(VANTA_X86_SIMD)
    if(simd_detail::backend()==simd_detail::Backend::Avx512){
        switch(p.width){case 1:return simd_detail::sum512<1>(d,n);case 2:return simd_detail::sum512<2>(d,n);case 4:return simd_detail::sum512<4>(d,n);}
    }
    if(simd_detail::backend()==simd_detail::Backend::Avx2){
        switch(p.width){case 1:return simd_detail::sum2<1>(d,n);case 2:return simd_detail::sum2<2>(d,n);case 4:return simd_detail::sum2<4>(d,n);}
    }
#elif defined(VANTA_ARM_SIMD)
    if(simd_detail::backend()==simd_detail::Backend::Neon){
        switch(p.width){case 1:return simd_detail::sum_neon<1>(d,n);case 2:return simd_detail::sum_neon<2>(d,n);case 4:return simd_detail::sum_neon<4>(d,n);}
    }
#endif
    return packedSum(p);
}
inline I packedDot(const Packed& a,const Packed& b){
    simd_detail::check_pair(a,b);
    if(a.width==b.width && a.width<=2){
        [[maybe_unused]] const auto* x=a.payload.data();[[maybe_unused]] const auto* y=b.payload.data();[[maybe_unused]] const auto n=a.count;
#if defined(VANTA_X86_SIMD)
        if(simd_detail::backend()==simd_detail::Backend::Avx512)return a.width==1?simd_detail::dot512<1>(x,y,n):simd_detail::dot512<2>(x,y,n);
        if(simd_detail::backend()==simd_detail::Backend::Avx2)return a.width==1?simd_detail::dot2<1>(x,y,n):simd_detail::dot2<2>(x,y,n);
#elif defined(VANTA_ARM_SIMD)
        if(simd_detail::backend()==simd_detail::Backend::Neon)return a.width==1?simd_detail::dot_neon<1>(x,y,n):simd_detail::dot_neon<2>(x,y,n);
#endif
    }
    return simd_detail::scalar_dot_valid(a,b);
}
inline I packedVectorSumSquares(const Packed& p){return packedDot(p,p);}
inline Packed packedVectorAdd(const Packed& a,const Packed& b){
    simd_detail::check_pair(a,b);
    const auto* x=a.payload.data();const auto* y=b.payload.data();const auto n=a.count;
    const unsigned width=simd_detail::dispatch(a.width,[&](auto wa){
        return simd_detail::dispatch(b.width,[&](auto wb){
            return simd_detail::add_width<wa.value,wb.value>(x,y,n);
        });
    });
    need(n<=MaxBytes/width,"packed size limit");
    // Construct just the final immutable frame, exactly as pack() does.
    std::vector<Octet> bytes(Header+n*width,0);
    std::memcpy(bytes.data(),"VPK1",4);
    bytes[4]=static_cast<Octet>(width);
    for(unsigned j=0;j<4;++j)bytes[8+j]=static_cast<Octet>(n>>(8*j));
    auto* out=bytes.data()+Header;
    if(n){
        std::size_t done=0;
        if(a.width==b.width){
#if defined(VANTA_X86_SIMD)
            // AVX2 output writer also used on AVX512 selection. AVX512
            // dispatch above explicitly requires AVX2 as well.
            const auto isa=simd_detail::backend();
            if(isa==simd_detail::Backend::Avx2||isa==simd_detail::Backend::Avx512)
                done=simd_detail::dispatch(a.width,[&](auto w){return simd_detail::write_add2<w.value>(x,y,out,n,width);});
#elif defined(VANTA_ARM_SIMD)
            if(simd_detail::backend()==simd_detail::Backend::Neon)
                done=simd_detail::dispatch(a.width,[&](auto w){return simd_detail::write_add_neon<w.value>(x,y,out,n,width);});
#endif
        }
        if(n-done)simd_detail::dispatch(a.width,[&](auto wa){
            simd_detail::dispatch(b.width,[&](auto wb){
                simd_detail::add_scalar<wa.value,wb.value>(x+done*wa.value,y+done*wb.value,out+done*width,n-done,width);
            });
        });
    }
    const auto check=crc(crc(0,bytes.data(),12),out,bytes.size()-Header);
    for(unsigned j=0;j<4;++j)bytes[12+j]=static_cast<Octet>(check>>(8*j));
    Bytes frame(std::move(bytes));
    return {frame.slice(Header,frame.size-Header),frame,n,width};
}

} // namespace vd
