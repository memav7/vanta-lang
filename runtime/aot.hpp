#pragma once
// Checked, narrowly scoped support for the experimental AOT source backend.
// Trusted host/compiler only; not a sandbox, no general allocation accounting.
#include "parallel.hpp"
#include "async_pool.hpp"
#include "numeric.hpp"
#include "float_text.hpp"
#include "data.hpp"
#include "immutable_list.hpp"
#include "compact_text.hpp"
#include "record_value.hpp"
#include "packed_kernels.hpp"
#include "paged_data.hpp"
#include "columnar.hpp"
#include "simd.hpp"
#include "parallel_packed.hpp"
#ifdef VANTA_WITH_ZSTD
#include "fast_codec.hpp"
#endif
#include <algorithm>
#include <charconv>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <limits>
#include <memory>
#include <initializer_list>
#include <string>
#include <vector>
#include <stdexcept>
#include <type_traits>

namespace va {

struct Unit { friend bool operator==(Unit,Unit){return true;} friend bool operator!=(Unit,Unit){return false;} };
struct Error:std::runtime_error {using std::runtime_error::runtime_error;};
inline thread_local std::uint64_t fuel=10'000'000;
inline thread_local unsigned depth=0;
inline std::size_t out_left=1'000'000;
inline int argc=0;
inline char** argv=nullptr;
inline void need(bool ok,const char* why){if(!ok)throw Error(why);}
inline thread_local const std::atomic<bool>* scope_cancel=nullptr;
inline void tick(std::uint64_t n=1){
    if(scope_cancel && scope_cancel->load(std::memory_order_acquire))throw Error("async task cancelled");
    need(n<=fuel,"execution budget exceeded");fuel-=n;
}
struct Frame {Frame(){tick();need(depth<128,"call depth exceeded");++depth;}~Frame(){--depth;}};
inline I add(I a,I b){I r;need(!__builtin_add_overflow(a,b,&r),"integer overflow");return r;}
inline I sub(I a,I b){I r;need(!__builtin_sub_overflow(a,b,&r),"integer overflow");return r;}
inline I mul(I a,I b){I r;need(!__builtin_mul_overflow(a,b,&r),"integer overflow");return r;}
inline I neg(I a){return sub(0,a);}
inline I mod(I a,I b){need(b!=0,"division by zero");if(a==std::numeric_limits<I>::min()&&b==-1)return 0;I r=a%b;if(r&&((r<0)!=(b<0)))r+=b;return r;}
inline double finite(double x){need(std::isfinite(x),"non-finite floating-point result");return x;}
inline double add(double a,double b){return finite(a+b);}
inline double sub(double a,double b){return finite(a-b);}
inline double mul(double a,double b){return finite(a*b);}
inline double div(double a,double b){need(b!=0,"division by zero");return finite(a/b);}
inline double div(I a,I b){need(b!=0,"division by zero");return vn::int_div(a,b);}
inline double neg(double a){return finite(-a);}
#define VA_MIXED(op) inline double op(I a,double b){return op(static_cast<double>(a),b);} inline double op(double a,I b){return op(a,static_cast<double>(b));}
VA_MIXED(add) VA_MIXED(sub) VA_MIXED(mul) VA_MIXED(div)
#undef VA_MIXED
inline Text add(const Text&a,const Text&b){
    need(a.size()<=1'000'000 && b.size()<=1'000'000-a.size(),"string size exceeded");
    std::string out;out.reserve(a.size()+b.size());out.append(a.view());out.append(b.view());
    return Text(std::move(out));
}

// Compiler-private field access; nominal source types are checked before
// lowering. Native field variants are independently checked by vr::Record.
inline vr::Record __v8_recEmpty(){tick();return {};}
inline vr::Record __v8_recPushInt(const vr::Record&r,I x){tick(1+r.size());return r.push(x);}
inline vr::Record __v8_recPushBool(const vr::Record&r,bool x){tick(1+r.size());return r.push(x);}
inline vr::Record __v8_recPushFloat(const vr::Record&r,double x){tick(1+r.size());return r.push(x);}
inline vr::Record __v8_recPushString(const vr::Record&r,const Text& x){
    tick(1+r.size()+x.size()/64);need(x.size()<=vr::max_string_bytes,"record string bounds exceeded");
    return r.push(std::make_shared<const std::string>(x.view()));
}
inline vr::Record __v8_recPushRecord(const vr::Record&r,const vr::Record& x){tick(1+r.size());return r.push(x);}
inline I __v8_recGetInt(const vr::Record&r,I i){tick();return r.get<I>(i);}
inline bool __v8_recGetBool(const vr::Record&r,I i){tick();return r.get<bool>(i);}
inline double __v8_recGetFloat(const vr::Record&r,I i){tick();return r.get<double>(i);}
inline Text __v8_recGetString(const vr::Record&r,I i){auto p=r.get<vr::String>(i);tick(1+p->size()/64);return Text(*p);}
inline vr::Record __v8_recGetRecord(const vr::Record&r,I i){tick();return r.get<vr::Record>(i);}
inline L __v8_collectionFail(I code){throw vr::Error(vr::collection_error(code));}
// Immutable scalar list values use shared contiguous backing (vector<bool>
// deliberately uses packed storage); copying a handle does not copy elements.
template<class T> class ScalarList {
    std::shared_ptr<const std::vector<T>> values_;
    static auto checked(std::initializer_list<T> xs){
        need(xs.size()<=100000,"collection limit exceeded");
        return std::make_shared<const std::vector<T>>(xs);
    }
public:
    ScalarList(std::initializer_list<T> xs):values_(checked(xs)){}
    std::size_t size()const{return values_->size();}
    auto begin()const{return values_->begin();}
    auto end()const{return values_->end();}
    T operator[](std::size_t i)const{return (*values_)[i];}
    friend bool operator==(const ScalarList&a,const ScalarList&b){return *a.values_==*b.values_;}
    friend bool operator!=(const ScalarList&a,const ScalarList&b){return !(a==b);}
};
// Only the compiler emits this helper for list-of-list literals. Charge
// the outer logical elements before allocating; child handles share
// backing rather than copying their trees.
template<class T> ScalarList<T> nestedList(std::initializer_list<T> xs){
    need(xs.size()<=100000,"collection limit exceeded");
    tick(xs.size());
    return ScalarList<T>(xs);
}
// Recursive structural equality is bounded by fuel, even for repeated
// references to a shared list tree (logical traversal can exceed RSS).
template<class T> bool nestedEqual(const T& a,const T& b){tick();return a==b;}
inline bool nestedEqual(const Text& a,const Text& b){
    tick(1+std::min(a.size(),b.size())/64);
    return a==b;
}
inline bool nestedEqual(const L& a,const L& b){
    tick();
    if(a.size()!=b.size())return false;
    for(std::size_t i=0;i<a.size();++i)if(!nestedEqual(a[i],b[i]))return false;
    return true;
}
template<class T> bool nestedEqual(const ScalarList<T>& a,const ScalarList<T>& b){
    tick();
    if(a.size()!=b.size())return false;
    auto j=b.begin();
    for(const auto& item:a){
        if(!nestedEqual(item,*j))return false;
        ++j;
    }
    return true;
}
template<class T> I len(const ScalarList<T>&x){return static_cast<I>(x.size());}
template<class T> T index(const ScalarList<T>&x,I i){need(i>=0 && static_cast<std::uint64_t>(i)<x.size(),"index out of bounds");return x[static_cast<std::size_t>(i)];}
inline I len(const L& x){return static_cast<I>(x.size());}
inline I len(const Text& s){I n=0;for(unsigned char c:s.view())if((c&0xc0)!=0x80)++n;return n;}
inline I index(const L& v,I i){need(i>=0 && static_cast<std::uint64_t>(i)<v.size(),"index out of bounds");return v[static_cast<std::size_t>(i)];}
inline void emit(std::string_view s){need(s.size()<=out_left,"output budget exceeded");out_left-=s.size();need(std::fwrite(s.data(),1,s.size(),stdout)==s.size(),"output failed");}
inline void show(I x){emit(std::to_string(x));}
inline void show(double x){emit(vvm::float_text(x));}
inline void show(bool x){emit(x?"true":"false");}
inline void show(Unit){emit("unit");}
inline void show(const Text& s){emit(s.view());}
inline void show(const L& v){emit("[");bool first=true;for(I x:v){tick();if(!first)emit(", ");show(x);first=false;}emit("]");}
template<class T> void show(const ScalarList<T>&v){emit("[");bool first=true;for(T x:v){tick();if(!first)emit(", ");show(x);first=false;}emit("]");}
template<class T> Unit print(const T& v){show(v);emit("\n");return {};}
inline void bound(const L& v){need(v.size()<=100000,"collection limit exceeded");}
inline L sortInts(const L& v){bound(v);tick(v.size()*18);auto out=v.values();std::sort(out.begin(),out.end());return L(std::move(out));}
inline I binarySearch(const L& v,I target){bound(v);tick(v.size());need(std::is_sorted(v.begin(),v.end()),"binary search requires sorted input");auto it=std::lower_bound(v.begin(),v.end(),target);return it!=v.end()&&*it==target?static_cast<I>(it-v.begin()):-1;}
class SortedInts {
    L values_;
public:
    explicit SortedInts(const L& values):values_(values){bound(values);tick(values.size());need(std::is_sorted(values.begin(),values.end()),"binary search requires sorted input");}
    I find(I target) const {std::size_t n=values_.size();for(;n;n>>=1)tick();auto it=std::lower_bound(values_.begin(),values_.end(),target);return it!=values_.end()&&*it==target?static_cast<I>(it-values_.begin()):-1;}
};
inline SortedInts sortedInts(const L&v){return SortedInts(v);}
inline I sortedSearch(const SortedInts&v,I target){return v.find(target);}
inline L topInts(const L& v,I k){bound(v);need(k>=0&&k<=100000,"top-k budget exceeded");auto n=std::min(v.size(),static_cast<std::size_t>(k));tick(v.size()*18);std::vector<I> out(n);std::partial_sort_copy(v.begin(),v.end(),out.begin(),out.end(),std::greater<I>());return L(std::move(out));}
// The source checker proves the target is deterministic guest-only code
// with no native, I/O or nested async calls. AOT has the same trusted-only
// status as before; it is not a sandbox for hostile C++ modifications.
struct AsyncMapBatch {
    std::shared_ptr<std::vector<I>> out;
    vd::AsyncPool::Batch batch;
    L join(){
        need(batch.join(),"async task failed");
        auto values=std::move(*out);
        out.reset();
        return L(std::move(values));
    }
};
template<class F> AsyncMapBatch startAsyncMap(const L& xs,F worker){
    const auto n=xs.size();
    need(n<=32,"async batch exceeds 32 jobs");
    auto out=std::make_shared<std::vector<I>>(n);
    if(!n)return {std::move(out),{}};
    auto share=fuel/(2*n);need(share>0,"insufficient async execution budget");
    fuel-=share*n;
    auto parent_depth=depth;
    vd::AsyncPool::Batch handle;
    try{
        handle=vd::guestAsyncPool().submit(n,
            [xs,worker,out,share,parent_depth](std::size_t i,const std::atomic<bool>& cancelled){
                // Restore the worker's thread-local state on success or fault.
                struct Restore {
                    std::uint64_t fuel_ = fuel;
                    unsigned depth_ = depth;
                    const std::atomic<bool>* cancel_ = scope_cancel;
                    ~Restore(){fuel=fuel_;depth=depth_;scope_cancel=cancel_;}
                } restore;
                fuel=share;depth=parent_depth;scope_cancel=&cancelled;
                (*out)[i]=worker(xs[i]);
            });
    }catch(const std::exception&){throw Error("async scheduler admission failed");}
    return {std::move(out),std::move(handle)};
}
template<class F> L asyncMap(const L& xs,F worker){return startAsyncMap(xs,worker).join();}
inline L parallelSquares(const L& v){bound(v);tick(v.size());return L(vvm::parallel_squares(v.values()));}
inline std::uint64_t magnitude(I x){return x<0?std::uint64_t(-(x+1))+1:std::uint64_t(x);}
inline I reduceSquares(I initial,const L& v) {
    bound(v);tick(v.size()*2);
    if(v.empty())return initial;
    // Fuse range proof and speculative unsigned modular accumulation into
    // one memory pass. Unsigned multiply/add are defined even on overflow.
    // Return the accumulated value only if max_abs^2 * n is proven <= I64_MAX,
    // which establishes that no mathematical intermediate or total overflowed.
    // Otherwise recompute in order using exact checked signed arithmetic.
    std::uint64_t m=0, candidate=0;
    for(I x:v) {
        m=std::max(m,magnitude(x));
        const auto u=static_cast<std::uint64_t>(x);
        candidate+=u*u;
    }
    const auto per=initial>=0?std::uint64_t(std::numeric_limits<I>::max()-initial)/v.size():0;
    if(initial>=0&&(m==0||m<=per/m))return initial+static_cast<I>(candidate);
    I total=initial;
    for(I x:v)total=add(total,mul(x,x));
    return total;
}
inline I sumSquares(const L& v){return reduceSquares(0,v);}
inline bool trySumBlock(I& initial,const I* values,std::size_t count) {
    // Prove that all signed prefixes stay in range, or perform the
    // original checked additions in their original order. The unsigned
    // candidate is modular; never use it without a proof. For negative x,
    // u ^ sign_mask is |x|-1; for nonnegative x it is x. OR of these
    // magnitudes plus one bounds every |x|. OR and unsigned addition
    // are vectorizable.
    if(count<256)return false;
    constexpr auto hi=static_cast<std::uint64_t>(std::numeric_limits<I>::max());
    constexpr auto lo=static_cast<std::uint64_t>(std::numeric_limits<I>::min());
    const auto start=static_cast<std::uint64_t>(initial);
    // Unsigned differences compute exact positive and negative headroom.
    const auto room=std::min(hi-start,start-lo);
    const auto per=room/count;
    // Cheap rejection; not the proof. Check every element below.
    if(!per||magnitude(values[0])>per||magnitude(values[count/2])>per
            ||magnitude(values[count-1])>per)return false;
    std::uint64_t upper=0, candidate=start;
    for(std::size_t i=0;i<count;++i) {
        const auto u=static_cast<std::uint64_t>(values[i]);
        const auto sign_mask=std::uint64_t(0)-(u>>63);
        upper|=u^sign_mask;
        candidate+=u;
    }
    if(upper>=per)return false; // upper+1 <= floor(room/count)
    // Convert bits to signed without an out-of-range signed cast.
    initial=candidate<=hi?static_cast<I>(candidate):-1-static_cast<I>(~candidate);
    return true;
}
// Keep the larger adaptive loop out of the tiny-list hot path. The compiler
// can still inline the bounded loop below into generated call sites.
#if defined(__GNUC__) || defined(__clang__)
__attribute__((noinline))
#endif
inline I reduceSumLarge(I total,const std::vector<I>&xs) {
    // Narrow blocks are usually provable. A failed coarse proof can be
    // caused by one cancelling wide pair; retry with finer blocks instead
    // of abandoning speculation for the entire list. Four continuously
    // unprovable fine blocks indicate that the ordered scalar path is a
    // better fit. Promote after 16 successes to retain the narrow fast path.
    constexpr std::size_t coarse_size=4096, fine_size=256;
    bool fine=false;
    unsigned failed=0, good=0;
    for(std::size_t offset=0;offset<xs.size();) {
        const auto count=std::min(fine?fine_size:coarse_size,xs.size()-offset);
        if(trySumBlock(total,xs.data()+offset,count)) {
            failed=0;
            if(fine&&++good==coarse_size/fine_size) {
                fine=false;good=0;
            }
        } else {
            if(!fine && count>fine_size) {
                fine=true;failed=good=0;
                continue; // No change to total; retry same offset.
            }
            good=0;
            if(++failed==4) {
                for(;offset<xs.size();++offset)total=add(total,xs[offset]);
                return total;
            }
            for(std::size_t i=0;i<count;++i)total=add(total,xs[offset+i]);
        }
        offset+=count;
    }
    return total;
}
inline I reduceSum(I total,const L&v) {
    bound(v);tick(v.size()*2);
    const auto& xs=v.values();
    if(xs.size()>=256)return reduceSumLarge(total,xs);
    for(I x:xs)total=add(total,x);
    return total;
}
// Reversed source spelling used to lower as a general loop. Preserve
// its per-iteration fuel/trap ordering when there is insufficient fuel.
inline I reduceSumReversed(I initial,const L&v) {
    bound(v);
    if(v.size()*2<=fuel)return reduceSum(initial,v);
    I total=initial;for(I x:v){tick();tick();total=add(x,total);}return total;
}
inline I parse(const char* p){
    std::size_t n=0;while(n<=21&&p[n])++n;need(n<=21,"invalid integer argument");const std::string_view s(p,n);
    I x=0;auto [end,err]=std::from_chars(s.data(),s.data()+s.size(),x);
    need(err==std::errc{}&&end==s.data()+s.size(),"invalid integer argument");return x;
}
inline I argInt(I i){need(i>=0&&i<argc-1,"argument index out of range");return parse(argv[i+1]);}
inline L argInts(){need(argc>=1&&argc-1<=100000,"argument count exceeded");std::vector<I> r;r.reserve(static_cast<std::size_t>(argc-1));for(int i=1;i<argc;++i){tick();r.push_back(parse(argv[i]));}return L(std::move(r));}
// Opaque binary/packed values are immutable and share backing storage.
inline vd::Bytes bytesFromHex(const Text&s){tick(1+s.size()/64);return vd::fromHex(s.view());}
inline Text bytesToHex(const vd::Bytes&b){tick(1+b.size/64);return Text(vd::toHex(b));}
inline vd::Bytes asciiEncode(const Text&s){return vd::encode8(s.view(),true);}
inline Text asciiDecode(const vd::Bytes&b){return Text(vd::decode8(b,true));}
inline vd::Bytes latin1Encode(const Text&s){return vd::encode8(s.view(),false);}
inline Text latin1Decode(const vd::Bytes&b){return Text(vd::decode8(b,false));}
inline vd::Bytes utf8Encode(const Text&s){return vd::utf8Encode(s.view());}
inline Text utf8Decode(const vd::Bytes&b){return Text(vd::utf8Decode(b));}
inline I byteLength(const vd::Bytes&b){return static_cast<I>(b.size);}
inline I byteAt(const vd::Bytes&b,I i){need(i>=0,"negative byte index");return b.at(static_cast<std::size_t>(i));}
inline vd::Packed packInts(const L&xs){bound(xs);tick(xs.size());return vd::pack(xs.values());}
inline I packedSumWhere(const vd::Packed&k,const vd::Packed&v,I lo,I hi){tick(k.count*2);return vd::columnarFilterSum(k,v,lo,hi).sum;}
#ifdef VANTA_WITH_ZSTD
inline vd::Bytes zstdCompress(const vd::Bytes&b,I level){need(level>=1&&level<=9,"zstd level");tick(1+b.size/64);return vd::zstdCompress(b,static_cast<int>(level));}
inline vd::Bytes zstdDecompress(const vd::Bytes&b,I cap){need(cap>=0&&cap<=vd::MaxBytes,"zstd output policy");tick(1+b.size/64+static_cast<std::uint64_t>(cap)/64);return vd::zstdDecompress(b,cap);}
#endif
inline I packedVectorSum(const vd::Packed&p){tick(p.count);return vd::packedVectorSum(p);}
inline I packedVectorSumSquares(const vd::Packed&p){tick(p.count*2);return vd::packedVectorSumSquares(p);}
inline vd::Packed packedVectorAdd(const vd::Packed&a,const vd::Packed&b){tick(a.count*3+1);return vd::packedVectorAdd(a,b);}
inline I packedDot(const vd::Packed&a,const vd::Packed&b){tick(a.count*2);return vd::packedDot(a,b);}
inline I packedParallelDot(const vd::Packed&a,const vd::Packed&b){tick(a.count*2);return vd::packedParallelDot(a,b);}
inline Text simdBackend(){return Text(std::string(vd::simdBackend()));}
inline I packedSum(const vd::Packed&p){return va::packedVectorSum(p);}
inline I packedSumSquares(const vd::Packed&p){return va::packedVectorSumSquares(p);}
inline vd::PagedPacked packPages(const vd::Packed&p,I page,I cache,I level){
    need(page>=4096&&page<=1024*1024&&cache>=0&&cache<=vd::MaxBytes&&level>=0&&level<=9,"page policy limit");
    tick(1+p.payload.size/64);return vd::PagedPacked(p,static_cast<std::size_t>(page),static_cast<std::size_t>(cache),static_cast<int>(level));
}
inline I pagedCount(const vd::PagedPacked&p){return static_cast<I>(p.count());}
inline I pagedAt(const vd::PagedPacked&p,I i){tick(1+p.page_bytes()/64);return p.at(i);}
inline I packedCount(const vd::Packed&p){return static_cast<I>(p.count);}
inline I packedWidth(const vd::Packed&p){return p.width;}
inline I packedAt(const vd::Packed&p,I index){return vd::packedAt(p,index);}
inline L packedToList(const vd::Packed&p){need(p.count<=100000,"language list limit");tick(p.count);return L(vd::unpack(p));}
inline vd::Bytes packedSerialize(const vd::Packed&p){tick(1+p.payload.size/64);return vd::serialize(p);}
inline vd::Packed packedDeserialize(const vd::Bytes&b){tick(1+b.size/64);return vd::deserialize(b);}
inline vd::Bytes gzipCompress(const vd::Bytes&b,I level){need(level>=0&&level<=9,"gzip level");tick(1+b.size/64);return vd::gzip(b,static_cast<int>(level));}
inline vd::Bytes gzipDecompress(const vd::Bytes&b,I cap){tick(1+b.size/64);return vd::gunzip(b,cap);}
}
