#include "fast_codec.hpp"
#include <iostream>
#include <random>

using namespace vd;
static std::size_t checks=0;
static void require(bool ok,const char* why){
    ++checks;
    if(!ok)throw std::runtime_error(why);
}
template<class F> static void rejects(F f,const char* why){
    bool rejected=false;
    try{f();}catch(const vd::Error&){rejected=true;}
    require(rejected,why);
}
static bool equal(const Bytes&a,const Bytes&b){
    return a.size==b.size&&(!a.size||std::equal(a.data(),a.data()+a.size,b.data()));
}
static Bytes repeat(std::size_t n){std::vector<Octet> a(n);for(std::size_t i=0;i<n;++i)a[i]=static_cast<Octet>(i%17);return Bytes(std::move(a));}
static Bytes randomBytes(std::size_t n){std::vector<Octet> a(n);std::mt19937 gen(142857);for(auto& x:a)x=static_cast<Octet>(gen());return Bytes(std::move(a));}
static Bytes concat(const Bytes&a,const Bytes&b){
    std::vector<Octet> x;
    if(a.size)x.insert(x.end(),a.data(),a.data()+a.size);
    if(b.size)x.insert(x.end(),b.data(),b.data()+b.size);
    return Bytes(std::move(x));
}
int main(){
    try{
        for(const auto n: {0u,1u,17u,65535u,65536u,65537u,131072u,131073u,1024u*1024}){
            for(int type=0;type<2;++type){
                const Bytes payload=type?randomBytes(n):repeat(n);
                for(const int level:{1,3,9}){
                    const auto encoded=zstdCompress(payload,level);
                    require(encoded.size>0&&ZSTD_getFrameContentSize(encoded.data(),encoded.size)==payload.size,"known content size");
                    require(equal(zstdDecompress(encoded,static_cast<I>(payload.size)),payload),"round trip");
                    // Validate the produced standard frame independently with one-shot libzstd.
                    std::vector<Octet> raw(std::max<std::size_t>(1,payload.size));
                    const auto rc=ZSTD_decompress(raw.data(),raw.size(),encoded.data(),encoded.size);
                    require(!ZSTD_isError(rc)&&rc==payload.size&&(!rc||std::equal(raw.data(),raw.data()+rc,payload.data())),
                            "libzstd interoperability");
                    if(payload.size)
                        rejects([&]{(void)zstdDecompress(encoded,static_cast<I>(payload.size-1));},"limit under declared size");
                }
            }
        }
        const auto data=repeat(65537);
        const auto encoded=zstdCompress(data);
        rejects([&]{(void)zstdCompress(data,0);},"level zero");
        rejects([&]{(void)zstdCompress(data,10);},"level high");
        rejects([&]{(void)zstdDecompress(encoded,-1);},"negative cap");
        rejects([&]{(void)zstdDecompress(encoded,static_cast<I>(MaxBytes)+1);},"oversized cap");
        rejects([&]{(void)zstdDecompress(Bytes(),100);},"empty input");
        rejects([&]{(void)zstdDecompress(concat(encoded,encoded),static_cast<I>(2*data.size));},"concatenation");
        rejects([&]{(void)zstdDecompress(concat(encoded,Bytes(std::vector<Octet>{0})),static_cast<I>(data.size));},"trailing bytes");
        rejects([&]{(void)zstdDecompress(Bytes(std::vector<Octet>{0x50,0x2a,0x4d,0x18,0,0,0,0}),0);},"skippable frame");
        for(std::size_t i=0;i<encoded.size;++i)
            rejects([&]{(void)zstdDecompress(encoded.slice(0,i),static_cast<I>(data.size));},"truncation");
        std::vector<Octet> corrupt(encoded.data(),encoded.data()+encoded.size);
        corrupt.back()^=1;
        rejects([&]{(void)zstdDecompress(Bytes(corrupt),static_cast<I>(data.size));},"checksum corruption");
        corrupt[0]^=1;
        rejects([&]{(void)zstdDecompress(Bytes(corrupt),static_cast<I>(data.size));},"magic corruption");
        // Offset slices and forged views; public aggregate-like Bytes members
        // shouldn't permit unchecked access at this host boundary.
        const auto padded=concat(Bytes(std::vector<Octet>{1,2,3}),encoded);
        require(equal(zstdDecompress(padded.slice(3,encoded.size),static_cast<I>(data.size)),data),"slice");
        Bytes invalid=data;invalid.offset=data.size+1;
        rejects([&]{(void)zstdCompress(invalid);},"invalid view offset");
        invalid=data;invalid.owner.reset();
        rejects([&]{(void)zstdDecompress(invalid,static_cast<I>(data.size));},"invalid view owner");
        invalid=data;invalid.size=data.size+1;
        rejects([&]{(void)zstdCompress(invalid);},"invalid view size");
        // External standard frame omitting content size is prohibited by
        // the strict cross-engine policy, even with a generous output cap.
        fast_codec_detail::CPtr ctx(ZSTD_createCCtx(),&ZSTD_freeCCtx);
        require(static_cast<bool>(ctx),"ctx");
        require(!ZSTD_isError(ZSTD_CCtx_setParameter(ctx.get(),ZSTD_c_contentSizeFlag,0)),"external frame setting");
        std::vector<Octet> raw(ZSTD_compressBound(data.size));
        const auto compressed=ZSTD_compress2(ctx.get(),raw.data(),raw.size(),data.data(),data.size);
        require(!ZSTD_isError(compressed),"external compress");
        raw.resize(compressed);const Bytes unknown(std::move(raw));
        require(ZSTD_getFrameContentSize(unknown.data(),unknown.size)==ZSTD_CONTENTSIZE_UNKNOWN,"unknown size");
        rejects([&]{(void)zstdDecompress(unknown,static_cast<I>(data.size));},"external unknown size");
        rejects([&]{(void)zstdDecompress(unknown,static_cast<I>(data.size-1));},"unknown size limit");
        // Default one-shot Zstd frame with a known nonzero size and no checksum
        // is still standard and supported. Its empty variant is not canonical.
        std::vector<Octet> ext(ZSTD_compressBound(data.size));
        const auto extSize=ZSTD_compress(ext.data(),ext.size(),data.data(),data.size,3);
        require(!ZSTD_isError(extSize),"external known compress");
        ext.resize(extSize);
        require(equal(zstdDecompress(Bytes(std::move(ext)),static_cast<I>(data.size)),data),"external known size");
        std::vector<Octet> extEmpty(ZSTD_compressBound(0));
        const auto emptySize=ZSTD_compress(extEmpty.data(),extEmpty.size(),"",0,3);
        require(!ZSTD_isError(emptySize),"external empty compress");
        extEmpty.resize(emptySize);
        rejects([&]{(void)zstdDecompress(Bytes(extEmpty),0);},"empty canonical policy");
        const auto empty=zstdCompress(Bytes());
        rejects([&]{(void)zstdDecompress(concat(empty,empty),0);},"empty concatenated");
        rejects([&]{(void)zstdDecompress(empty.slice(0,empty.size-1),0);},"empty truncated");
        // Non-single-segment frame, 32 MiB window, declared content size 1.
        // It carries a raw block with one byte, so the header-policy check,
        // not decompressed bytes, prevents an oversized advertised window.
        const Bytes largeWindow(std::vector<Octet>{
            0x28,0xb5,0x2f,0xfd,0x80,0x78,0x01,0x00,0x00,0x00,0x09,0x00,0x00,0x41});
        require(ZSTD_getFrameContentSize(largeWindow.data(),largeWindow.size)==1,"large window known size");
        rejects([&]{(void)zstdDecompress(largeWindow,1);},"advertised window limit");
        // A fully compressible maximum-sized payload succeeds; incompressible
        // data that expands past the compressed output limit fails closed.
        const auto maximum=repeat(MaxBytes);
        require(equal(zstdDecompress(zstdCompress(maximum),MaxBytes),maximum),"maximum input");
        rejects([&]{(void)zstdCompress(Bytes(std::vector<Octet>(MaxBytes+1)));},"oversized input");
        rejects([&]{(void)zstdCompress(randomBytes(MaxBytes));},"compressed output cap");
        std::cout<<"fast codec checks passed: "<<checks<<" (libzstd "<<ZSTD_versionString()<<")\n";
        return 0;
    }catch(const std::exception& e){std::cerr<<"fast codec test failure: "<<e.what()<<"\n";return 1;}
}
