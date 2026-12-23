#pragma once
// Vanta v0.6 host-native two-column scans and VCL1 framing.
// No materialization in the scan; width checked once, arithmetic failures
// checked in input order. Wire input is an immutable, bounded byte view;
// CRC protects accidental corruption, not authenticity.
#include "packed_kernels.hpp"
#include <type_traits>
#include <utility>

namespace vd {
struct ColumnSum {
    I sum=0;
    std::size_t count=0;
    bool operator==(const ColumnSum& other)const noexcept {
        return sum==other.sum&&count==other.count;
    }
};
constexpr std::size_t MaxColumnGroups=4096;

namespace column_detail {
inline void check_pair(const Packed& keys,const Packed& values) {
    packed_detail::check_extent(keys);
    packed_detail::check_extent(values);
    need(keys.count==values.count,"column row count mismatch");
}

template<class F>
decltype(auto) dispatch(unsigned width,F&& f) {
    switch(width) {
        case 1:return f(std::integral_constant<unsigned,1>{});
        case 2:return f(std::integral_constant<unsigned,2>{});
        case 4:return f(std::integral_constant<unsigned,4>{});
        case 8:return f(std::integral_constant<unsigned,8>{});
        default:throw Error("invalid column width");
    }
}

template<unsigned K,unsigned V>
ColumnSum filter_sum(const Octet* keys,const Octet* values,std::size_t n,I lo,I hi) {
    ColumnSum result;
    // For <=32-bit elements, even MaxCount of the maximum absolute signed
    // value cannot overflow an int64, including partial sums. Use a mask and
    // one fused pass, allowing vectorization on optimizing toolchains.
    for(std::size_t i=0;i<n;++i) {
        const I key=packed_detail::read<K>(keys+i*K);
        const bool match=key>=lo&&key<=hi;
        if constexpr(V<8) {
            const I x=packed_detail::read<V>(values+i*V);
            // Multiplication by a 0/1 mask keeps signed widening explicit.
            result.sum+=x*static_cast<I>(match);
            result.count+=match;
        } else {
            // Do not accumulate nonmatching values; wide additions retain
            // checked row-order semantics (no overflow then cancellation).
            if(match) {
                result.sum=packed_detail::checked_add(
                    result.sum,packed_detail::read<V>(values+i*V));
                ++result.count;
            }
        }
    }
    return result;
}

template<unsigned K,unsigned V>
void grouped_sum(const Octet* keys,const Octet* values,std::size_t n,
                 std::vector<ColumnSum>& out) {
    for(std::size_t i=0;i<n;++i) {
        const I key=packed_detail::read<K>(keys+i*K);
        need(key>=0&&static_cast<std::uint64_t>(key)<out.size(),
             "column group key out of range");
        auto& group=out[static_cast<std::size_t>(key)];
        const I x=packed_detail::read<V>(values+i*V);
        if constexpr(V<8)group.sum+=x;
        else group.sum=packed_detail::checked_add(group.sum,x);
        ++group.count;
    }
}

inline void check_byte_view(const Bytes& b) {
    need(b.owner&&b.offset<=b.owner->size()&&b.size<=b.owner->size()-b.offset,
         "invalid column byte view");
}
inline Packed checked_column_frame(const Packed& p) {
    packed_detail::check_extent(p);
    // A normally-created Packed owns an existing VPK1 frame. Never trust a
    // public host-supplied frame which conflicts with its payload.
    if(p.frame.size) {
        check_byte_view(p.frame);
        const auto framed=deserialize(p.frame);
        need(framed.count==p.count&&framed.width==p.width&&
             framed.payload.owner==p.payload.owner&&framed.payload.offset==p.payload.offset,
             "inconsistent column frame");
        return framed;
    }
    // A host-created payload-only column needs a new wire frame.
    return deserialize(serialize(p));
}
} // namespace column_detail

// Inclusive range predicate on keys, fused count and sum of corresponding
// values. O(rows) time; O(1) auxiliary data; signed overflow is an error.
inline ColumnSum columnarFilterSum(const Packed& keys,const Packed& values,I lo,I hi) {
    column_detail::check_pair(keys,values);
    need(lo<=hi,"invalid column filter range");
    return column_detail::dispatch(keys.width,[&](auto k){
        return column_detail::dispatch(values.width,[&](auto v){
            return column_detail::filter_sum<k.value,v.value>(
                keys.payload.data(),values.payload.data(),keys.count,lo,hi);
        });
    });
}

// Group keys are dense nonnegative integers in [0, groupCount).
// Empty groups have count=0 and sum=0. Reject unexpected IDs rather than
// allocating arbitrary maps or silently dropping rows. O(groupCount) output.
inline std::vector<ColumnSum> columnarGroupedSum(const Packed& keys,const Packed& values,
                                                std::size_t groupCount) {
    column_detail::check_pair(keys,values);
    need(groupCount>0&&groupCount<=MaxColumnGroups,"column group count limit");
    std::vector<ColumnSum> out(groupCount);
    column_detail::dispatch(keys.width,[&](auto k){
        column_detail::dispatch(values.width,[&](auto v){
            column_detail::grouped_sum<k.value,v.value>(
                keys.payload.data(),values.payload.data(),keys.count,out);
        });
    });
    return out;
}

// Two-column frame (VCL1): 4-byte magic, two little-endian uint32 frame
// lengths, followed by exactly two complete VPK1 frames. Each has CRC and
// row count. Neither CRC nor framing supplies confidentiality/authentication.
// Decoding validates a complete caller-provided buffer and retains its owner;
// no column payload copy. Encoding streams borrowed scatter/gather segments
// to a synchronous sink (which MUST copy if it keeps bytes after returning).
class ColumnBatch {
    Packed keys_,values_;
    explicit ColumnBatch(Packed keys,Packed values)
        :keys_(std::move(keys)),values_(std::move(values)) {
        column_detail::check_pair(keys_,values_);
    }
public:
    static constexpr std::size_t WireHeader=12;
    static constexpr std::size_t MaxWireBytes=WireHeader+2*(Header+8*MaxCount);
    static_assert(MaxWireBytes<=MaxBytes+Header,"batch exceeds bounded Bytes");
    static ColumnBatch fromColumns(const Packed& keys,const Packed& values) {
        column_detail::check_pair(keys,values);
        return ColumnBatch(column_detail::checked_column_frame(keys),
                           column_detail::checked_column_frame(values));
    }
    static ColumnBatch fromWire(const Bytes& wire) {
        column_detail::check_byte_view(wire);
        need(wire.size>=WireHeader+2*Header&&wire.size<=MaxWireBytes,
             "column batch size limit");
        need(wire.at(0)=='V'&&wire.at(1)=='C'&&wire.at(2)=='L'&&wire.at(3)=='1',
             "column batch magic");
        const auto a=getle(wire,4,4),b=getle(wire,8,4);
        need(a>=Header&&a<=wire.size-WireHeader&&b>=Header&&
             b==wire.size-WireHeader-a,"column batch length mismatch");
        auto keys=deserialize(wire.slice(WireHeader,static_cast<std::size_t>(a)));
        auto values=deserialize(wire.slice(WireHeader+static_cast<std::size_t>(a),
                                           static_cast<std::size_t>(b)));
        return ColumnBatch(std::move(keys),std::move(values));
    }
    const Packed& keys()const noexcept{return keys_;}
    const Packed& values()const noexcept{return values_;}
    std::size_t rowCount()const noexcept{return keys_.count;}
    std::size_t wireSize()const noexcept{return WireHeader+keys_.frame.size+values_.frame.size;}
    template<class Sink> void writeTo(Sink&& sink)const {
        // Retain owning copies even if a reentrant user callback replaces the
        // batch. Header and borrowed pointers are valid during each callback.
        const Bytes a=keys_.frame,b=values_.frame;
        column_detail::check_byte_view(a);column_detail::check_byte_view(b);
        need(a.size>=Header&&b.size>=Header,"invalid column frame");
        std::array<Octet,WireHeader> header{{'V','C','L','1'}};
        for(unsigned i=0;i<4;++i) {
            header[4+i]=static_cast<Octet>(a.size>>(8*i));
            header[8+i]=static_cast<Octet>(b.size>>(8*i));
        }
        sink(header.data(),header.size());
        sink(a.data(),a.size);
        sink(b.data(),b.size);
    }
};
} // namespace vd
