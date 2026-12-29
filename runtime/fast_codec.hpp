#pragma once
// Vanta v0.6 bounded Zstandard codec. Standard Zstd frames, not an
// application-specific envelope. Libzstd owns the compression algorithm.
// This is a native host API (not a cryptographic authentication primitive).
#include "data.hpp"
#include <zstd.h>

namespace vd {
namespace fast_codec_detail {
constexpr std::size_t Chunk=64*1024;
constexpr int MaxWindowLog=24; // 16 MiB decoder window ceiling.
inline void checkView(const Bytes& b){
    need(b.owner&&b.offset<=b.owner->size()&&b.size<=b.owner->size()-b.offset,
         "invalid byte view");
    need(b.size<=MaxBytes,"zstd input limit");
}
inline const void* nonNullData(const Bytes& b){
    static constexpr Octet dummy=0;
    return b.size?b.data():&dummy;
}
inline void check(std::size_t rc,const char* what){need(!ZSTD_isError(rc),what);}
inline void append(std::vector<Octet>& out,const Octet* data,std::size_t n,std::size_t cap,bool final_chunk=false){
    need(n<=cap-out.size(),"zstd output limit");
    if(n){
        const auto required=out.size()+n;
        if(required>out.capacity()){
            // Avoid reserving a full compression bound for highly compressible data.
            out.reserve(final_chunk?required:std::min(cap,std::max(required,2*out.capacity())));
        }
        out.insert(out.end(),data,data+n);
    }
}
using CPtr=std::unique_ptr<ZSTD_CCtx,decltype(&ZSTD_freeCCtx)>;
using DPtr=std::unique_ptr<ZSTD_DCtx,decltype(&ZSTD_freeDCtx)>;
}
inline Bytes zstdCompress(const Bytes& b,int level=3){
    using namespace fast_codec_detail;
    checkView(b);need(level>=1&&level<=9,"zstd level limit");
    CPtr ctx(ZSTD_createCCtx(),&ZSTD_freeCCtx);
    need(static_cast<bool>(ctx),"zstd compression context failed");
    check(ZSTD_CCtx_setParameter(ctx.get(),ZSTD_c_compressionLevel,level),"zstd compression level failed");
    check(ZSTD_CCtx_setParameter(ctx.get(),ZSTD_c_checksumFlag,1),"zstd checksum configuration failed");
    check(ZSTD_CCtx_setParameter(ctx.get(),ZSTD_c_contentSizeFlag,1),"zstd size configuration failed");
    check(ZSTD_CCtx_setPledgedSrcSize(ctx.get(),static_cast<unsigned long long>(b.size)),"zstd input size failed");
    ZSTD_inBuffer in{nonNullData(b),b.size,0};
    std::vector<Octet> chunk(Chunk);  // heap: keeps native stack use small
    std::vector<Octet> out;
    for(;;){
        const auto before=in.pos;
        ZSTD_outBuffer buf{chunk.data(),std::min(Chunk,MaxBytes-out.size()+1),0};
        const auto rc=ZSTD_compressStream2(ctx.get(),&buf,&in,ZSTD_e_end);
        check(rc,"zstd compression failed");
        append(out,chunk.data(),buf.pos,MaxBytes,rc==0);
        if(rc==0){need(in.pos==in.size,"zstd incomplete input");break;}
        need(buf.pos||in.pos!=before,"zstd compression stalled");
    }
    return Bytes(std::move(out));
}

inline Bytes zstdDecompress(const Bytes& b,I max_output){
    using namespace fast_codec_detail;
    checkView(b);
    need(max_output>=0&&static_cast<std::uint64_t>(max_output)<=MaxBytes,
         "zstd output policy limit");
    const auto cap=static_cast<std::size_t>(max_output);
    // Only standard Zstandard frames; reject legacy/skippable frames,
    // dictionary-dependent input, concatenation and arbitrary trailing bytes.
    need(b.size>=4&&b.at(0)==0x28&&b.at(1)==0xb5&&b.at(2)==0x2f&&b.at(3)==0xfd,
         "invalid zstd frame magic");
    const auto declared=ZSTD_getFrameContentSize(b.data(),b.size);
    need(declared!=ZSTD_CONTENTSIZE_ERROR&&declared!=ZSTD_CONTENTSIZE_UNKNOWN,
         "zstd frame content size required");
    need(ZSTD_getDictID_fromFrame(b.data(),b.size)==0,"zstd dictionary not supported");
    need(declared<=static_cast<unsigned long long>(cap),"zstd declared size exceeds limit");
    // The standard frame-header single-segment bit makes its content size
    // the window. Otherwise the following window descriptor encodes a
    // 10..41-bit base and a fractional step. Check the advertised value
    // as well as constraining libzstd's actual streaming allocation; a
    // decoder's single-pass shortcut need not allocate an entire window.
    if((b.at(4)&0x20)==0){
        const auto descriptor=b.at(5);
        const std::uint64_t base=std::uint64_t{1}<<(10+(descriptor>>3));
        need(base+(base/8)*(descriptor&7)<=MaxBytes,"zstd window limit");
    }
    // Canonical empty checksum-bearing frame for parity with the source
    // adapter, which cannot otherwise reliably validate empty frames with
    // its one-shot bounded API. Valid alternative empty frames are rejected.
    if(declared==0){
        static constexpr std::array<Octet,13> empty{0x28,0xb5,0x2f,0xfd,0x24,0x00,0x01,0x00,0x00,0x99,0xe9,0xd8,0x51};
        need(b.size==empty.size()&&std::equal(empty.begin(),empty.end(),b.data()),"noncanonical empty zstd frame");
        return Bytes();
    }
    const auto limit=static_cast<std::size_t>(declared);
    DPtr ctx(ZSTD_createDCtx(),&ZSTD_freeDCtx);
    need(static_cast<bool>(ctx),"zstd decoder context failed");
    check(ZSTD_DCtx_setParameter(ctx.get(),ZSTD_d_windowLogMax,MaxWindowLog),
          "zstd window configuration failed");
    ZSTD_inBuffer in{b.data(),b.size,0};
    std::vector<Octet> chunk(Chunk);  // heap: keeps native stack use small
    std::vector<Octet> out;
    // Do not allocate based on a potentially attacker-controlled declared size.
    // Instead grow as bytes are decoded (with the independent output ceiling).
    for(;;){
        const auto before=in.pos;
        ZSTD_outBuffer buf{chunk.data(),std::min(Chunk,limit-out.size()+1),0};
        const auto rc=ZSTD_decompressStream(ctx.get(),&buf,&in);
        check(rc,"invalid zstd frame");
        append(out,chunk.data(),buf.pos,limit,rc==0);
        if(rc==0){need(in.pos==in.size,"unexpected trailing zstd data");break;}
        need(buf.pos||in.pos!=before,"truncated zstd frame");
    }
    need(out.size()==declared,"zstd content size mismatch");
    return Bytes(std::move(out));
}
}
