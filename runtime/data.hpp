#pragma once
// Vanta compact data runtime. Wire format interoperable with vanta/data.py.
// No implicit text decoding, arbitrary native pointer access, or unchecked inflate.
#include <algorithm>
#include <array>
#include <cstdint>
#include <limits>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>
#include <zlib.h>

namespace vd {
using I=std::int64_t;using Octet=std::uint8_t;
constexpr std::size_t MaxBytes=16*1024*1024, MaxCount=1'000'000, Header=16, MaxText=1'000'000;
struct Error:std::runtime_error{using std::runtime_error::runtime_error;};
inline void need(bool ok,const char* why){if(!ok)throw Error(why);}
struct Bytes {
    std::shared_ptr<const std::vector<Octet>> owner;
    std::size_t offset=0,size=0;
    Bytes():owner(std::make_shared<const std::vector<Octet>>()){}
    explicit Bytes(std::vector<Octet> b):owner(std::make_shared<const std::vector<Octet>>(std::move(b))),size(owner->size()){need(size<=MaxBytes+Header,"byte size limit");}
    // These fields remain public for native host interoperability. Reject
    // inconsistent views before doing pointer arithmetic; bytecode guests
    // can create views only through the validated constructors/operations.
    void validate()const {
        need(owner&&offset<=owner->size()&&size<=owner->size()-offset&&size<=MaxBytes+Header,
             "invalid immutable byte view");
    }
    Bytes slice(std::size_t pos,std::size_t n)const {
        validate();
        need(pos<=size&&n<=size-pos,"slice out of bounds");
        auto b=*this;b.offset+=pos;b.size=n;return b;
    }
    const Octet* data()const{validate();return offset?owner->data()+offset:owner->data();}
    Octet at(std::size_t pos)const{validate();need(pos<size,"byte index out of bounds");return (*owner)[offset+pos];}
};
inline std::size_t utf8step(std::string_view s,std::size_t& i) {
    need(i<s.size(),"invalid UTF-8");
    auto c=static_cast<unsigned char>(s[i++]);
    if(c<128)return c;
    unsigned k=0,v=0,min=0;
    if(c>=0xc2&&c<=0xdf){k=1;v=c&31;min=0x80;}
    else if(c>=0xe0&&c<=0xef){k=2;v=c&15;min=0x800;}
    else if(c>=0xf0&&c<=0xf4){k=3;v=c&7;min=0x10000;}
    else throw Error("invalid UTF-8");
    need(k<=s.size()-i,"truncated UTF-8");
    while(k--){auto b=static_cast<unsigned char>(s[i++]);need((b&0xc0)==0x80,"invalid UTF-8 continuation");v=v*64+(b&63);}
    need(v>=min&&v<=0x10ffff&&!(v>=0xd800&&v<=0xdfff),"invalid UTF-8 scalar");
    return v;
}
inline Bytes utf8Encode(std::string_view s){
    need(s.size()<=MaxText,"text limit");for(std::size_t i=0;i<s.size();)utf8step(s,i);
    return Bytes(std::vector<Octet>(s.begin(),s.end()));
}
inline std::string utf8Decode(const Bytes& b){
    b.validate();
    need(b.size<=MaxText,"text limit");
    std::string s;if(b.size)s.assign(reinterpret_cast<const char*>(b.data()),b.size);
    for(std::size_t i=0;i<s.size();)utf8step(s,i);
    return s;
}
inline Bytes encode8(std::string_view s,bool ascii){
    need(s.size()<=MaxText,"text limit");std::vector<Octet> out;out.reserve(s.size());
    for(std::size_t i=0;i<s.size();){auto v=utf8step(s,i);need(v<=(ascii?127u:255u),"character not representable");out.push_back(static_cast<Octet>(v));}
    return Bytes(std::move(out));
}
inline std::string decode8(const Bytes& b,bool ascii){
    b.validate();
    need(b.size<=MaxText,"text limit");std::string out;out.reserve(b.size);
    for(std::size_t i=0;i<b.size;++i){
        auto v=b.at(i);need(!ascii||v<=127,"invalid ASCII");
        if(v<128){need(out.size()<MaxText,"text limit");out.push_back(static_cast<char>(v));}
        else{need(out.size()+2<=MaxText,"text limit");out.push_back(static_cast<char>(0xc0|(v>>6)));out.push_back(static_cast<char>(0x80|(v&63)));}
    }
    return out;
}
inline int digit(char c){if(c>='0'&&c<='9')return c-'0';if(c>='a'&&c<='f')return c-'a'+10;if(c>='A'&&c<='F')return c-'A'+10;throw Error("invalid hexadecimal byte");}
inline Bytes fromHex(std::string_view s){
    need(s.size()%2==0&&s.size()<=MaxText,"invalid hex length");
    std::vector<Octet> out;out.reserve(s.size()/2);
    for(std::size_t i=0;i<s.size();i+=2)out.push_back(static_cast<Octet>((digit(s[i])<<4)|digit(s[i+1])));
    return Bytes(std::move(out));
}
inline std::string toHex(const Bytes& b){
    b.validate();
    need(b.size<=MaxText/2,"hex text limit");static constexpr char h[]="0123456789abcdef";
    std::string out;out.reserve(b.size*2);
    for(std::size_t i=0;i<b.size;++i){auto v=b.at(i);out.push_back(h[v>>4]);out.push_back(h[v&15]);}return out;
}
inline void addle(std::vector<Octet>&b,std::uint64_t v,unsigned w){need(w<=8,"invalid integer encoding width");for(unsigned j=0;j<w;++j)b.push_back(static_cast<Octet>(v>>(8*j)));}
inline std::uint64_t getle(const Bytes& b,std::size_t i,unsigned w){need(w<=8&&i<=b.size&&w<=b.size-i,"frame length");const auto* data=b.data();std::uint64_t v=0;for(unsigned j=0;j<w;++j)v|=std::uint64_t(data[i+j])<<(8*j);return v;}
inline unsigned width_for(I lo,I hi){
    if(lo>=-128&&hi<=127)return 1;
    if(lo>=-32768&&hi<=32767)return 2;
    if(lo>=std::numeric_limits<std::int32_t>::min()&&hi<=std::numeric_limits<std::int32_t>::max())return 4;
    return 8;
}
struct Packed {
    Bytes payload, frame; // frame is retained only when decode can share it
    std::size_t count=0;
    unsigned width=1;
};
inline void validatePackedExtent(const Packed& p) {
    need(p.width==1||p.width==2||p.width==4||p.width==8,"invalid packed width");
    need(p.count<=MaxCount&&p.payload.size==p.count*p.width,"invalid packed extent");
    p.payload.validate();
}
inline uLong crc(uLong initial,const Octet* p,std::size_t n);
namespace wire_detail {
// Dispatch once by width: each row writes exactly W bytes. Explicit shifts
// preserve the little-endian wire format even on a big-endian host and avoid
// alignment-dependent stores or pointer aliasing.
template<unsigned W> inline void encode_values(Octet* out,const std::vector<I>& xs) {
    static_assert(W==1||W==2||W==4||W==8,"unsupported packed width");
    for (std::size_t i=0;i<xs.size();++i) {
        const auto u=static_cast<std::uint64_t>(xs[i]);
        for(unsigned j=0;j<W;++j)out[i*W+j]=static_cast<Octet>(u>>(8*j));
    }
}
}
inline Packed pack(const std::vector<I>& xs) {
    need(xs.size()<=MaxCount,"packed count limit");I lo=0,hi=0;
    for(auto x:xs){lo=std::min(lo,x);hi=std::max(hi,x);}
    unsigned w=width_for(lo,hi);need(xs.size()<=MaxBytes/w,"packed size limit");
    // Construct the immutable wire image directly: one buffer allocation,
    // then both the logical packed payload and serialized frame share storage.
    // Size once; no per-byte capacity/size updates in the hot encode loop.
    // Value-initialization initializes flags, reserved bytes, and the CRC slot.
    std::vector<Octet> data(Header+xs.size()*w);
    data[0]='V';data[1]='P';data[2]='K';data[3]='1';data[4]=static_cast<Octet>(w);
    for(unsigned j=0;j<4;++j)data[8+j]=static_cast<Octet>(xs.size()>>(8*j));
    auto* payload=data.data()+Header;
    switch(w) {
        case 1:wire_detail::encode_values<1>(payload,xs);break;
        case 2:wire_detail::encode_values<2>(payload,xs);break;
        case 4:wire_detail::encode_values<4>(payload,xs);break;
        default:wire_detail::encode_values<8>(payload,xs);break;
    }
    auto check=crc(crc(0,data.data(),12),data.data()+Header,data.size()-Header);
    for(unsigned j=0;j<4;++j)data[12+j]=static_cast<Octet>(check>>(8*j));
    Bytes frame(std::move(data));
    return {frame.slice(Header,frame.size-Header),frame,xs.size(),w};
}
inline I packedAt(const Packed& p,I index){
    validatePackedExtent(p);
    need(index>=0&&static_cast<std::uint64_t>(index)<p.count,"packed index limit");
    auto u=getle(p.payload,static_cast<std::size_t>(index)*p.width,p.width);
    const auto sign=std::uint64_t(1)<<(p.width*8-1);
    if(!(u&sign))return static_cast<I>(u);
    const auto mask=p.width==8?~std::uint64_t(0):((std::uint64_t(1)<<(p.width*8))-1);
    return -1-static_cast<I>((~u)&mask);
}
template<unsigned W> inline void unpack_fixed(const Octet* data,std::vector<I>& out){
    constexpr auto sign=std::uint64_t(1)<<(8*W-1);
    constexpr auto mask=[]{if constexpr(W==8)return ~std::uint64_t(0);else return (std::uint64_t(1)<<(8*W))-1;}();
    for(std::size_t i=0;i<out.size();++i){
        std::uint64_t u=0;
        for(unsigned j=0;j<W;++j)u|=std::uint64_t(data[i*W+j])<<(8*j);
        out[i]=(u&sign)?-1-static_cast<I>((~u)&mask):static_cast<I>(u);
    }
}
inline std::vector<I> unpack(const Packed&p){
    validatePackedExtent(p);
    std::vector<I> out(p.count);
    switch(p.width){
        case 1:unpack_fixed<1>(p.payload.data(),out);break;
        case 2:unpack_fixed<2>(p.payload.data(),out);break;
        case 4:unpack_fixed<4>(p.payload.data(),out);break;
        case 8:unpack_fixed<8>(p.payload.data(),out);break;
    }
    return out;
}
inline uLong crc(uLong initial,const Octet* p,std::size_t n){
    need(n<=MaxBytes+Header&&(!n||p),"checksum size or view limit");
    return n?crc32(initial,reinterpret_cast<const Bytef*>(p),static_cast<uInt>(n)):initial;
}
inline Packed deserialize(const Bytes&b);
inline Bytes serialize(const Packed&p){
    validatePackedExtent(p);
    p.frame.validate();
    if(p.frame.size){
        const auto parsed=deserialize(p.frame);
        need(parsed.count==p.count&&parsed.width==p.width&&parsed.payload.owner==p.payload.owner&&
             parsed.payload.offset==p.payload.offset,"inconsistent packed frame");
        return p.frame;
    }
    std::vector<Octet> b; b.reserve(Header+p.payload.size);
    for(char c:std::string("VPK1"))b.push_back(static_cast<Octet>(c));
    b.push_back(static_cast<Octet>(p.width));b.push_back(0);addle(b,0,2);addle(b,p.count,4);
    auto check=crc(crc(0,b.data(),b.size()),p.payload.data(),p.payload.size);
    addle(b,check,4);
    if(p.payload.size)b.insert(b.end(),p.payload.data(),p.payload.data()+p.payload.size);
    return Bytes(std::move(b));
}
inline Packed deserialize(const Bytes&b){
    b.validate();
    need(b.size>=Header&&b.size<=MaxBytes+Header,"frame size limit");
    need(b.at(0)=='V'&&b.at(1)=='P'&&b.at(2)=='K'&&b.at(3)=='1',"frame magic");
    auto w=b.at(4);need((w==1||w==2||w==4||w==8)&&b.at(5)==0&&getle(b,6,2)==0,"frame flags or width");
    auto n=getle(b,8,4);need(n<=MaxCount&&n<=MaxBytes/w&&b.size==Header+n*w,"frame length mismatch");
    auto body=b.slice(Header,b.size-Header);
    need(crc(crc(0,b.data(),12),body.data(),body.size)==getle(b,12,4),"frame CRC mismatch");
    return {body,b,static_cast<std::size_t>(n),w};
}
struct ZGuard {
    z_stream z{};bool inflate_mode, ready=false;
    explicit ZGuard(bool inflate):inflate_mode(inflate){}
    ~ZGuard(){if(ready){if(inflate_mode)inflateEnd(&z);else deflateEnd(&z);}}
};
inline Bytes gzip(const Bytes& b,int level=3){
    b.validate();
    need(b.size<=MaxBytes&&level>=0&&level<=9,"gzip input or level limit");
    ZGuard g(false);need(deflateInit2(&g.z,level,Z_DEFLATED,31,8,Z_DEFAULT_STRATEGY)==Z_OK,"gzip initialization failed");g.ready=true;
    g.z.next_in=const_cast<Bytef*>(reinterpret_cast<const Bytef*>(b.data()));g.z.avail_in=static_cast<uInt>(b.size);
    std::array<Octet,65536> buf{};std::vector<Octet> out;
    for(;;){g.z.next_out=buf.data();g.z.avail_out=buf.size();
        auto status=deflate(&g.z,Z_FINISH);auto n=buf.size()-g.z.avail_out;
        need(n<=MaxBytes-out.size(),"gzip output limit");out.insert(out.end(),buf.data(),buf.data()+n);
        if(status==Z_STREAM_END)break;
        need(status==Z_OK,"gzip failed");
    }
    return Bytes(std::move(out));
}
inline Bytes gunzip(const Bytes& b,I max_output){
    b.validate();
    need(b.size<=MaxBytes&&max_output>=0&&static_cast<std::uint64_t>(max_output)<=MaxBytes,"gzip policy limit");
    ZGuard g(true);need(inflateInit2(&g.z,31)==Z_OK,"gzip initialization failed");g.ready=true;
    g.z.next_in=const_cast<Bytef*>(reinterpret_cast<const Bytef*>(b.data()));g.z.avail_in=static_cast<uInt>(b.size);
    std::array<Octet,65536> buf{};std::vector<Octet> out;const auto cap=static_cast<std::size_t>(max_output);
    for(;;){
        auto space=std::min(buf.size(),cap-out.size()+1);g.z.next_out=buf.data();g.z.avail_out=static_cast<uInt>(space);
        auto before=g.z.avail_in;auto status=inflate(&g.z,Z_NO_FLUSH);auto n=space-g.z.avail_out;
        need(n<=cap-out.size(),"gzip decompression limit");out.insert(out.end(),buf.data(),buf.data()+n);
        if(status==Z_STREAM_END){need(g.z.avail_in==0,"unexpected trailing gzip data");break;}
        need(status==Z_OK&&(n||g.z.avail_in!=before),"invalid or truncated gzip");
    }
    return Bytes(std::move(out));
}
}
