#pragma once
// Experimental internal register IR: independently verify VBC, then map
// every reachable instruction to fixed local and operand register slots.
// No guest-supplied register IR; only explicitly supported native calls.
#include "vvm.hpp"
#include "numeric.hpp"
#include "float_text.hpp"
#include "record_value.hpp"
#include "data.hpp"
#include "simd.hpp"
#include "columnar.hpp"
#include "paged_data.hpp"
#include "fast_codec.hpp"
#include "parallel.hpp"
#include <cstring>
#include <algorithm>
#include <charconv>
#include <chrono>
#include <limits>
#include <deque>
#include <string_view>
#include <utility>

namespace vvm::register_vm {
namespace detail {
inline void need(bool ok,const char* reason){if(!ok)throw Error(reason);}
constexpr std::size_t max_stack=4096,max_locals=4096,max_code=100000;
constexpr std::size_t unseen=std::numeric_limits<std::size_t>::max();

enum class Kind : std::uint8_t {Unset,Int,Bool,Unit,Float,List,String,Untrusted,Record,Sorted,Bytes,Packed,Paged};
struct Type {Kind scalar=Kind::Unset; std::uint8_t depth=0;};
inline Type kind(std::string_view name){
    unsigned depth=0;
    while(name.size()>6&&name.substr(0,5)=="List["&&name.back()==']'){
        need(++depth<=128,"register VM signature nesting limit");
        name.remove_prefix(5);name.remove_suffix(1);
    }
    Kind base=Kind::Unset;
    if(name=="Int")base=Kind::Int;
    if(name=="Float")base=Kind::Float;
    if(name=="Bool")base=Kind::Bool;
    if(name=="Unit")base=Kind::Unit;
    if(name=="String")base=Kind::String;
    if(name=="UntrustedString")base=Kind::Untrusted;
    if(name=="RecordValue")base=Kind::Record;
    if(name=="SortedInts")base=Kind::Sorted;
    if(name=="Bytes")base=Kind::Bytes;
    if(name=="PackedInts")base=Kind::Packed;
    if(name=="PagedPacked")base=Kind::Paged;
    need(base!=Kind::Unset,"register VM unsupported signature type");
    return {base,static_cast<std::uint8_t>(depth)};
}
inline bool host_scalar(Type t){
    return !t.depth&&(t.scalar==Kind::Unit||t.scalar==Kind::Int||t.scalar==Kind::Float||
        t.scalar==Kind::Bool||t.scalar==Kind::String);
}
inline bool supported_native(std::string_view name){
    return name=="__v8_collectionFail"||name=="__v8_recEmpty"||
        name=="__v8_recPushInt"||name=="__v8_recGetInt"||
        name=="__v8_recPushBool"||name=="__v8_recGetBool"||
        name=="__v8_recPushFloat"||name=="__v8_recGetFloat"||
        name=="__v8_recPushString"||name=="__v8_recGetString"||
        name=="__v8_recPushRecord"||name=="__v8_recGetRecord"||
        name=="sortInts"||name=="binarySearch"||name=="sortedInts"||
        name=="sortedSearch"||name=="topInts"||name=="parallelSquares"||
        name=="bytesFromHex"||name=="bytesToHex"||name=="byteLength"||name=="byteAt"||
        name=="asciiEncode"||name=="asciiDecode"||name=="latin1Encode"||name=="latin1Decode"||
        name=="utf8Encode"||name=="utf8Decode"||
        name=="packInts"||name=="packedCount"||name=="packedWidth"||name=="packedAt"||
        name=="packedToList"||name=="packedSerialize"||name=="packedDeserialize"||
        name=="packedVectorSum"||name=="packedVectorSumSquares"||name=="packedVectorAdd"||
        name=="packedDot"||name=="packedParallelDot"||name=="simdBackend"||
        name=="packedSumWhere"||name=="packedSum"||name=="packedSumSquares"||
        name=="gzipCompress"||name=="gzipDecompress"||name=="zstdCompress"||name=="zstdDecompress"||
        name=="packPages"||name=="pagedCount"||name=="pagedAt";
}
// Source constants have already passed strict UTF-8 verification before lowering.
inline std::string literal_text(std::string_view hex){
    if(hex=="-")return {};
    auto digit=[](char c)->unsigned{
        if(c>='0'&&c<='9')return unsigned(c-'0');
        if(c>='a'&&c<='f')return unsigned(c-'a'+10);
        if(c>='A'&&c<='F')return unsigned(c-'A'+10);
        throw Error("invalid encoded string");
    };
    need(!(hex.size()%2),"invalid encoded string");
    std::string out;out.reserve(hex.size()/2);
    for(std::size_t i=0;i<hex.size();i+=2)
        out.push_back(static_cast<char>((digit(hex[i])<<4)|digit(hex[i+1])));
    return out;
}
struct Cell {
    std::int64_t data=0;
    Kind type=Kind::Unset;
    static Cell integer(std::int64_t v){return {v,Kind::Int};}
    static Cell boolean(bool v){return {v?1:0,Kind::Bool};}
    static Cell unit(){return {0,Kind::Unit};}
    static Cell floating(double v){
        need(std::isfinite(v),"non-finite floating-point result");
        Cell out{0,Kind::Float};static_assert(sizeof(v)==sizeof(out.data));
        std::memcpy(&out.data,&v,sizeof(v));return out;
    }
    bool numeric()const{return type==Kind::Int||type==Kind::Float;}
    double number()const {
        need(numeric(),"expected numeric value");
        if(type==Kind::Int)return static_cast<double>(data);
        double v;std::memcpy(&v,&data,sizeof(v));return v;
    }
    std::int64_t as_int()const {need(type==Kind::Int,"expected Int value");return data;}
    bool as_bool()const {need(type==Kind::Bool,"expected Bool value");return data!=0;}
};
inline Cell from_host(const HostValue& v){
    switch(v.kind){
        case HostValue::Kind::Int:return Cell::integer(v.integer);
        case HostValue::Kind::Float:return Cell::floating(v.number);
        case HostValue::Kind::Bool:return Cell::boolean(v.boolean);
        case HostValue::Kind::Unit:return Cell::unit();
        default:throw Error("register VM unsupported host value");
    }
}
inline HostValue to_host(Cell v){
    HostValue out;
    switch(v.type){
        case Kind::Int:out.kind=HostValue::Kind::Int;out.integer=v.data;break;
        case Kind::Float:out.kind=HostValue::Kind::Float;out.number=v.number();break;
        case Kind::Bool:out.kind=HostValue::Kind::Bool;out.boolean=v.data!=0;break;
        case Kind::Unit:out.kind=HostValue::Kind::Unit;break;
        default:throw Error("invalid register VM result");
    }
    return out;
}
template<class T> T parse(std::string_view s){
    T value{};
    auto result=std::from_chars(s.data(),s.data()+s.size(),value);
    need(result.ec==std::errc{}&&result.ptr==s.data()+s.size(),"invalid register VM operand");
    return value;
}
enum class Op : std::uint8_t {
    Invalid,PushInt,PushFloat,PushBool,PushUnit,PushString,Load,Store,Neg,Not,
    Add,Sub,Mul,Div,Mod,Eq,Ne,Lt,Le,Gt,Ge,Jmp,Jf,Jt,Call,Ret,Pop,Dup,Try,EndTry,Throw,List,ListFlat,Index,Len,Print,Untrust,Native
};
inline Op decode(std::string_view op){
    if(op=="PUSHI")return Op::PushInt;
    if(op=="PUSHF")return Op::PushFloat;
    if(op=="PUSHB")return Op::PushBool;
    if(op=="PUSHU")return Op::PushUnit;
    if(op=="PUSHS")return Op::PushString;
    if(op=="LOAD")return Op::Load;
    if(op=="STORE")return Op::Store;
    if(op=="NEG")return Op::Neg;
    if(op=="NOT")return Op::Not;
    if(op=="ADD")return Op::Add;
    if(op=="SUB")return Op::Sub;
    if(op=="MUL")return Op::Mul;
    if(op=="DIV")return Op::Div;
    if(op=="MOD")return Op::Mod;
    if(op=="EQ")return Op::Eq;
    if(op=="NE")return Op::Ne;
    if(op=="LT")return Op::Lt;
    if(op=="LE")return Op::Le;
    if(op=="GT")return Op::Gt;
    if(op=="GE")return Op::Ge;
    if(op=="JMP")return Op::Jmp;
    if(op=="JF")return Op::Jf;
    if(op=="JT")return Op::Jt;
    if(op=="CALL")return Op::Call;
    if(op=="RET")return Op::Ret;
    if(op=="POP")return Op::Pop;
    if(op=="DUP")return Op::Dup;
    if(op=="TRY")return Op::Try;
    if(op=="ENDTRY")return Op::EndTry;
    if(op=="THROW")return Op::Throw;
    if(op=="LIST")return Op::List;
    if(op=="LISTFLAT")return Op::ListFlat;
    if(op=="INDEX")return Op::Index;
    if(op=="LEN")return Op::Len;
    if(op=="PRINT")return Op::Print;
    if(op=="UNTRUST")return Op::Untrust;
    throw Error("register VM unsupported opcode: "+std::string(op));
}
inline bool binary(Op op){return op>=Op::Add&&op<=Op::Ge;}
struct Ir {
    Op op=Op::Invalid;
    std::uint16_t dst=0,lhs=0,rhs=0,before=0,after=0,argc=0;
    std::uint32_t target=0;
    std::int64_t immediate=0;
};
struct Compiled {
    Type result{};
    std::size_t locals=0, max_height=0;
    std::vector<Type> params;
    std::vector<Ir> code;
};
inline std::uint16_t slot(std::size_t n){
    need(n<=max_locals+max_stack,"register VM slot limit exceeded");
    return static_cast<std::uint16_t>(n);
}
inline std::int64_t arithmetic(Op op,std::int64_t a,std::int64_t b){
    std::int64_t out=0;bool overflow=false;
    switch(op){
        case Op::Add:overflow=__builtin_add_overflow(a,b,&out);break;
        case Op::Sub:overflow=__builtin_sub_overflow(a,b,&out);break;
        case Op::Mul:overflow=__builtin_mul_overflow(a,b,&out);break;
        case Op::Mod:{
            need(b!=0,"division by zero");
            if(a==std::numeric_limits<std::int64_t>::min()&&b==-1)return 0;
            auto r=a%b;
            if(r&&((r<0)!=(b<0)))r+=b; // result lies strictly within range of divisor
            return r;
        }
        default:throw Error("invalid register VM arithmetic");
    }
    need(!overflow,"integer overflow");
    return out;
}
inline int compare_numeric(Cell a,Cell b){
    if(a.type==Kind::Int&&b.type==Kind::Int)return a.data<b.data?-1:a.data>b.data?1:0;
    if(a.type==Kind::Int)return vn::cmp(a.data,b.number());
    if(b.type==Kind::Int)return vn::cmp(a.number(),b.data);
    auto x=a.number(),y=b.number();return x<y?-1:x>y?1:0;
}
inline Cell arithmetic(Op op,Cell a,Cell b){
    need(a.numeric()&&b.numeric(),"expected numeric operands");
    if(op==Op::Mod) return Cell::integer(arithmetic(op,a.as_int(),b.as_int()));
    if(op==Op::Div){
        if(a.type==Kind::Int&&b.type==Kind::Int){
            need(b.data!=0,"division by zero");return Cell::floating(vn::int_div(a.data,b.data));
        }
        need(b.number()!=0,"division by zero");return Cell::floating(a.number()/b.number());
    }
    if(a.type==Kind::Int&&b.type==Kind::Int)return Cell::integer(arithmetic(op,a.data,b.data));
    auto x=a.number(),y=b.number();
    if(op==Op::Add)return Cell::floating(x+y);
    if(op==Op::Sub)return Cell::floating(x-y);
    if(op==Op::Mul)return Cell::floating(x*y);
    throw Error("invalid register VM arithmetic");
}
}

// The host selects one guest function. All source bytecode is verified first;
// then the transitive user-defined callees are lowered. Unsupported functions
// outside that call graph are not executed; unsupported instructions within it
// are rejected during preparation, even if an instruction is unreachable.
class Prepared {
    using Op=detail::Op;
    using Ir=detail::Ir;
    using Cell=detail::Cell;
    using Compiled=detail::Compiled;
    using Kind=detail::Kind;
    std::vector<Compiled> functions_;
    std::vector<std::string> literals_;
    std::size_t metadata_=0, instructions_=0;
    static Prepared lower(const Program& program,const std::string& entry){
        detail::need(entry.rfind("__v8_",0)!=0,"internal guest function cannot be host entrypoint");
        detail::need(program.functions.count(entry)!=0,"unknown host invocation target");
        Prepared out;
        std::map<std::string,std::size_t> ids;
        std::vector<std::string> names;
        auto include=[&](const std::string& name){
            auto [it,inserted]=ids.emplace(name,names.size());
            if(inserted)names.push_back(name);
            return it->second;
        };
        include(entry);
        for(std::size_t i=0;i<names.size();++i){
            // Do not keep a reference to names[i] across adding callees.
            const auto& fn=program.functions.at(names[i]);
            const auto result=detail::kind(fn.result);
            if(i==0)detail::need(detail::host_scalar(result),"register VM host invocation requires scalar result");
            for(const auto& t:fn.params){
                const auto type=detail::kind(t);
                if(i==0)detail::need(detail::host_scalar(type),"register VM host invocation requires scalar parameters");
            }
            for(const auto& ins:fn.code){
                auto op=detail::decode(ins.op);
                if(op==Op::Call){
                    if(program.functions.count(ins.args[0]))include(ins.args[0]);
                    else detail::need(detail::supported_native(ins.args[0]),"register VM rejects native calls");
                }
            }
        }
        out.functions_.resize(names.size());
        out.metadata_=sizeof(Prepared)+out.functions_.capacity()*sizeof(Compiled);
        for(std::size_t i=0;i<names.size();++i){
            const auto& fn=program.functions.at(names[i]);auto& dst=out.functions_[i];
            dst.locals=fn.locals;dst.result=detail::kind(fn.result);
            for(const auto& t:fn.params)dst.params.push_back(detail::kind(t));
            detail::need(fn.code.size()<=detail::max_code-out.instructions_,"register VM instruction limit exceeded");
            out.instructions_+=fn.code.size();
            dst.code.resize(fn.code.size());
            std::vector<std::size_t> heights(fn.code.size(),detail::unseen);
            std::deque<std::size_t> queue;
            auto enqueue=[&](std::size_t pc,std::size_t h){
                detail::need(pc<fn.code.size(),"register VM invalid control target");
                detail::need(h<=detail::max_stack,"register VM stack limit exceeded");
                if(heights[pc]==detail::unseen){heights[pc]=h;queue.push_back(pc);}
                else detail::need(heights[pc]==h,"register VM inconsistent join depth");
            };
            enqueue(0,0);
            while(!queue.empty()){
                auto pc=queue.front();queue.pop_front();auto h=heights[pc];
                const auto& src=fn.code[pc];auto& ir=dst.code[pc];
                ir.op=detail::decode(src.op);ir.before=detail::slot(h);
                std::size_t pop=0,push=0;
                switch(ir.op){
                    case Op::PushInt:ir.immediate=detail::parse<std::int64_t>(src.args[0]);push=1;break;
                    case Op::PushFloat:{
                        double value=0;detail::need(vvm::float_parse(src.args[0],value),"invalid register VM float");
                        ir.immediate=Cell::floating(value).data;push=1;break;
                    }
                    case Op::PushBool:ir.immediate=src.args[0]=="1";push=1;break;
                    case Op::PushUnit:push=1;break;
                    case Op::PushString:
                        ir.target=static_cast<std::uint32_t>(out.literals_.size());
                        out.literals_.push_back(detail::literal_text(src.args[0]));
                        push=1;break;
                    case Op::Load:push=1;break;
                    case Op::Store:case Op::Pop:case Op::Ret:case Op::Throw:pop=1;break;
                    case Op::Try:ir.target=detail::parse<std::uint32_t>(src.args[0]);break;
                    case Op::EndTry:break;
                    case Op::Neg:case Op::Not:case Op::Len:case Op::Print:case Op::Untrust:pop=1;push=1;break;
                    case Op::Index:pop=2;push=1;break;
                    case Op::List:case Op::ListFlat:
                        pop=detail::parse<std::size_t>(src.args[0]);ir.argc=detail::slot(pop);push=1;break;
                    default:
                        if(detail::binary(ir.op)){pop=2;push=1;}
                        else if(ir.op==Op::Call){pop=detail::parse<std::size_t>(src.args[1]);push=1;
                            ir.argc=detail::slot(pop);
                            auto target=ids.find(src.args[0]);
                            if(target!=ids.end())ir.target=static_cast<std::uint32_t>(target->second);
                            else {
                                const auto* spec=find_native(src.args[0]);
                                detail::need(spec&&detail::supported_native(spec->name),"register VM rejects native calls");
                                ir.op=Op::Native;ir.target=static_cast<std::uint32_t>(spec-natives);
                            }}
                        else if(ir.op==Op::Jmp||ir.op==Op::Jf||ir.op==Op::Jt){
                            pop=ir.op==Op::Jmp?0:1;
                            ir.target=detail::parse<std::uint32_t>(src.args[0]);
                        }else if(ir.op==Op::Dup){pop=1;push=2;}
                        else throw Error("invalid register VM lowering opcode");
                }
                detail::need(h>=pop,"register VM invalid operand depth");
                const auto base=h-pop,next=base+push;
                detail::need(next<=detail::max_stack,"register VM stack limit exceeded");
                ir.after=detail::slot(next);
                if(push)ir.dst=detail::slot(fn.locals+base);
                if(pop)ir.lhs=detail::slot(fn.locals+base);
                if(detail::binary(ir.op)||ir.op==Op::Index)ir.rhs=detail::slot(fn.locals+base+1);
                if(ir.op==Op::Load)ir.lhs=detail::slot(detail::parse<std::size_t>(src.args[0]));
                if(ir.op==Op::Store)ir.dst=detail::slot(detail::parse<std::size_t>(src.args[0]));
                if(ir.op==Op::Dup)ir.dst=detail::slot(fn.locals+h);
                dst.max_height=std::max(dst.max_height,std::max(h,next));
                if(ir.op==Op::Ret){detail::need(h==1,"register VM malformed return");continue;}
                if(ir.op==Op::Throw)continue;
                if(ir.op==Op::Try){
                    detail::need(h==0,"invalid exception handler stack");
                    // A guest throw unwinds to a clean operand file with one
                    // Int code. The full verifier has checked handler CFG joins.
                    enqueue(ir.target,1);
                    dst.max_height=std::max(dst.max_height,std::size_t{1});
                }
                if(ir.op==Op::Jmp||ir.op==Op::Jf||ir.op==Op::Jt)enqueue(ir.target,next);
                if(ir.op!=Op::Jmp)enqueue(pc+1,next);
            }
            out.metadata_+=dst.code.capacity()*sizeof(Ir)+dst.params.capacity()*sizeof(detail::Type);
        }
        out.metadata_+=out.literals_.capacity()*sizeof(std::string);
        for(const auto& value:out.literals_)out.metadata_+=value.capacity()+1;
        return out;
    }
    struct GuestThrow { std::int64_t code; };
    class Machine {
        const Prepared& p_;
        Limits limits_;
        std::uint64_t steps_;
        std::size_t allocation_,out_budget_,live_=0,frames_=0;
        std::ostream* output_;
        using Clock=std::chrono::steady_clock;
        Clock::time_point deadline_=Clock::time_point::max();
        unsigned poll_=0;
        bool controlled_;
        struct ListData { std::vector<Cell> cells; std::size_t depth; std::uint16_t tags; };
        // Append-only per-invocation arena: stable integer handles, no guest
        // pointers, cycles or mutation. Logical allocation is cumulative.
        std::vector<ListData> lists_;
        std::vector<std::string> texts_;
        std::vector<vd::Bytes> bytes_;
        std::vector<vd::Packed> packed_;
        std::vector<vd::PagedPacked> paged_;
        struct RecordData { std::vector<Cell> cells;std::size_t depth; };
        std::vector<RecordData> records_;
        void checkpoint(){
            if(controlled_&&((limits_.cancel&&limits_.cancel->load(std::memory_order_relaxed))||
                (limits_.timeout_ms&&Clock::now()>=deadline_)))throw Cancelled("execution cancelled or deadline exceeded");
        }
        void tick(std::uint64_t n=1){
            detail::need(n<=steps_,"execution step budget exceeded");steps_-=n;
            if(controlled_&&((++poll_&255u)==0))checkpoint();
        }
        void charge(std::size_t bytes){
            detail::need(bytes<=allocation_,"allocation budget exceeded");allocation_-=bytes;
        }
        template<class T> void arena_reserve(std::vector<T>& arena){
            if(arena.size()!=arena.capacity())return;
            detail::need(arena.capacity()<=std::numeric_limits<std::size_t>::max()/2,"allocation budget exceeded");
            const auto n=std::max<std::size_t>(1,arena.capacity()*2);
            detail::need(n<=allocation_/sizeof(T),"allocation budget exceeded");
            charge(n*sizeof(T));arena.reserve(n);
        }
        std::size_t utf8_len(std::string_view value){
            std::size_t count=0,pos=0;
            while(pos<value.size()){
                if((count&4095u)==0)checkpoint();
                auto c=static_cast<unsigned char>(value[pos++]);
                unsigned n=0,code=0,min=0;
                if(c<0x80){++count;continue;}
                if(c>=0xc2&&c<=0xdf){n=1;code=c&0x1f;min=0x80;}
                else if(c>=0xe0&&c<=0xef){n=2;code=c&0xf;min=0x800;}
                else if(c>=0xf0&&c<=0xf4){n=3;code=c&7;min=0x10000;}
                else throw Error("invalid UTF-8 string");
                detail::need(value.size()-pos>=n,"invalid UTF-8 string");
                for(unsigned i=0;i<n;++i){
                    auto d=static_cast<unsigned char>(value[pos++]);
                    detail::need((d&0xc0)==0x80,"invalid UTF-8 string");
                    code=(code<<6)|(d&0x3f);
                }
                detail::need(code>=min&&code<=0x10ffff&&!(code>=0xd800&&code<=0xdfff),"invalid UTF-8 string");
                ++count;
            }
            return count;
        }
        Cell publish_text(std::string value){
            arena_reserve(texts_);
            auto ix=texts_.size();texts_.push_back(std::move(value));
            return {static_cast<std::int64_t>(ix),Kind::String};
        }
        Cell make_text(std::string_view value,bool host){
            detail::need(value.size()<=limits_.string_bytes,"string byte limit exceeded");
            if(host){tick(value.size()/64);utf8_len(value);}
            charge(value.size()+1);
            checkpoint();
            return publish_text(std::string(value));
        }
        const std::string& text(Cell v)const{
            detail::need(v.type==Kind::String&&v.data>=0&&static_cast<std::size_t>(v.data)<texts_.size(),"invalid string value");
            return texts_[static_cast<std::size_t>(v.data)];
        }
        Cell concatenate(Cell a,Cell b){
            const auto& x=text(a);const auto& y=text(b);
            detail::need(x.size()<=limits_.string_bytes&&y.size()<=limits_.string_bytes-x.size(),"string byte limit exceeded");
            charge(x.size()+y.size()+1);
            std::string result;result.reserve(x.size()+y.size());result.append(x);result.append(y);
            checkpoint();return publish_text(std::move(result));
        }
        int compare_text(Cell a,Cell b){
            const auto& x=text(a);const auto& y=text(b);
            tick(std::min(x.size(),y.size())/64);
            auto cmp=x.compare(y);checkpoint();return cmp;
        }
        void change_live(std::size_t before,std::size_t after){
            detail::need(before<=live_,"invalid register VM live operands");
            detail::need(after<=limits_.stack_items-(live_-before),"operand stack limit exceeded");
            live_=live_-before+after;
        }
        const ListData& list(Cell v)const {
            detail::need(v.type==Kind::List&&v.data>=0&&static_cast<std::size_t>(v.data)<lists_.size(),"invalid list value");
            return lists_[static_cast<std::size_t>(v.data)];
        }
        static std::uint16_t tag(Kind k){return static_cast<std::uint16_t>(1u<<static_cast<unsigned>(k));}
        Cell publish_list(std::vector<Cell> cells){
            std::size_t depth=1;std::uint16_t tags=0;
            std::size_t checked=0;
            for(const auto& v:cells){
                if((++checked&255u)==0)checkpoint();
                tags|=tag(v.type);
                if(v.type==Kind::List)depth=std::max(depth,list(v).depth+1);
            }
            detail::need(depth<=128,"value nesting limit exceeded");
            arena_reserve(lists_);
            auto ix=lists_.size();lists_.push_back({std::move(cells),depth,tags});
            return {static_cast<std::int64_t>(ix),Kind::List};
        }
        Cell make_list(const Cell* cells,std::size_t count,bool flatten){
            std::size_t n=count;
            if(flatten){
                n=0;
                for(std::size_t i=0;i<count;++i){
                    const auto size=list(cells[i]).cells.size();
                    detail::need(size<=limits_.list_items-n,"collection length limit exceeded");
                    n+=size;
                }
                tick(count+n);
            }
            detail::need(n<=limits_.list_items,"invalid or oversized collection");
            charge(n*sizeof(Cell));
            std::vector<Cell> values;values.reserve(n);
            if(flatten){
                for(std::size_t i=0;i<count;++i){
                    const auto& chunk=list(cells[i]).cells;
                    values.insert(values.end(),chunk.begin(),chunk.end());
                    if((i&255u)==0)checkpoint();
                }
            }else if(count)values.insert(values.end(),cells,cells+count);
            return publish_list(std::move(values));
        }
        bool conforms(Cell v,detail::Type type){
            tick();
            if(!type.depth)return v.type==type.scalar;
            if(v.type!=Kind::List)return false;
            const auto& data=list(v);--type.depth;
            if(!type.depth){
                if((data.tags&~tag(type.scalar))!=0)return false;
                tick(data.cells.size());return true;
            }
            for(const auto& child:data.cells)if(!conforms(child,type))return false;
            return true;
        }
        bool printable(Cell v){
            tick();
            if(v.type==Kind::Untrusted||v.type==Kind::Record||v.type==Kind::Sorted||v.type==Kind::Bytes||v.type==Kind::Packed||v.type==Kind::Paged||v.type==Kind::Unset)return false;
            if(v.type==Kind::List)for(const auto& child:list(v).cells)if(!printable(child))return false;
            return true;
        }
        void append(std::string& out,std::string_view value){
            detail::need(out.size()<=out_budget_&&value.size()<=out_budget_-out.size(),"output budget exceeded");
            charge(value.size()+1);
            // Charge possible geometric slack as well as the actual fragment.
            if(value.size()>out.capacity()-out.size()){
                const auto n=out.size()+value.size();
                detail::need(n<=std::numeric_limits<std::size_t>::max()/2,"allocation budget exceeded");
                charge(n*2+1);
            }
            out.append(value);
        }
        void render(std::string& out,Cell v){
            tick();
            switch(v.type){
                case Kind::Unit:append(out,"unit");break;
                case Kind::Int:append(out,std::to_string(v.data));break;
                case Kind::Float:append(out,float_text(v.number()));break;
                case Kind::Bool:append(out,v.as_bool()?"true":"false");break;
                case Kind::String:append(out,text(v));break;
                case Kind::List:{
                    append(out,"[");bool first=true;
                    for(const auto& child:list(v).cells){
                        if(!first)append(out,", ");
                        render(out,child);first=false;
                    }
                    append(out,"]");break;
                }
                default:throw Error("cannot print opaque or untrusted value");
            }
        }
        void print(Cell v){
            detail::need(output_!=nullptr,"register VM PRINT requires output sink");
            detail::need(printable(v),"cannot print opaque or untrusted value");
            std::string result;render(result,v);append(result,"\n");
            checkpoint();out_budget_-=result.size();(*output_)<<result;
            detail::need(static_cast<bool>(*output_),"output write failed");checkpoint();
        }
        bool equal(Cell a,Cell b){
            tick();
            if(a.numeric()&&b.numeric())return detail::compare_numeric(a,b)==0;
            detail::need(a.type!=Kind::Unset&&a.type==b.type,"equality type mismatch");
            if(a.type==Kind::String)return compare_text(a,b)==0;
            if(a.type!=Kind::List)return a.data==b.data;
            const auto& x=list(a).cells;const auto& y=list(b).cells;
            if(x.size()!=y.size())return false;
            for(std::size_t i=0;i<x.size();++i)if(!equal(x[i],y[i]))return false;
            return true;
        }
        const RecordData& record(Cell v)const{
            static const RecordData empty{{},1};
            detail::need(v.type==Kind::Record,"invalid record value");
            if(v.data==-1)return empty;
            detail::need(v.data>=0&&static_cast<std::size_t>(v.data)<records_.size(),"invalid record value");
            return records_[static_cast<std::size_t>(v.data)];
        }
        Cell push_record(Cell owner,Cell value){
            const auto& r=record(owner);
            detail::need(r.cells.size()<vr::max_fields,"record bounds exceeded");
            tick(r.cells.size()+1);
            std::size_t depth=r.depth;
            if(value.type==Kind::Record)depth=std::max(depth,record(value).depth+1);
            if(value.type==Kind::String)detail::need(text(value).size()<=vr::max_string_bytes,"record string bounds exceeded");
            detail::need(depth<=vr::max_depth,"record bounds exceeded");
            charge((r.cells.size()+1)*sizeof(Cell));
            std::vector<Cell> fields;fields.reserve(r.cells.size()+1);
            fields.insert(fields.end(),r.cells.begin(),r.cells.end());
            fields.push_back(value);arena_reserve(records_);
            const auto ix=records_.size();records_.push_back({std::move(fields),depth});
            return {static_cast<std::int64_t>(ix),Kind::Record};
        }
        // Opaque byte handles never cross the scalar host ABI. All backing
        // owners are immutable, validated, and charged before construction.
        template<class T> void charge_owner(){charge(sizeof(T)+2*sizeof(void*));}
        Cell publish_bytes(vd::Bytes value){
            value.validate();checkpoint();
            arena_reserve(bytes_);
            const auto ix=bytes_.size();bytes_.push_back(std::move(value));
            return {static_cast<std::int64_t>(ix),Kind::Bytes};
        }
        const vd::Bytes& bytes(Cell v)const{
            detail::need(v.type==Kind::Bytes&&v.data>=0&&static_cast<std::size_t>(v.data)<bytes_.size(),"invalid byte value");
            return bytes_[static_cast<std::size_t>(v.data)];
        }
        Cell publish_native_text(std::string value){
            detail::need(value.size()<=limits_.string_bytes,"string byte limit exceeded");
            // The native codec's temporary output was already charged.
            // Conservatively charge the retained register text payload as well.
            charge(value.size()+1);checkpoint();
            return publish_text(std::move(value));
        }
        Cell publish_packed(vd::Packed value){
            vd::validatePackedExtent(value);checkpoint();arena_reserve(packed_);
            const auto ix=packed_.size();packed_.push_back(std::move(value));
            return {static_cast<std::int64_t>(ix),Kind::Packed};
        }
        const vd::Packed& packed(Cell v)const{
            detail::need(v.type==Kind::Packed&&v.data>=0&&static_cast<std::size_t>(v.data)<packed_.size(),"invalid packed value");
            return packed_[static_cast<std::size_t>(v.data)];
        }
        Cell publish_paged(vd::PagedPacked value){
            checkpoint();arena_reserve(paged_);
            const auto ix=paged_.size();paged_.push_back(std::move(value));
            return {static_cast<std::int64_t>(ix),Kind::Paged};
        }
        const vd::PagedPacked& paged(Cell v)const{
            detail::need(v.type==Kind::Paged&&v.data>=0&&static_cast<std::size_t>(v.data)<paged_.size(),"invalid paged value");
            return paged_[static_cast<std::size_t>(v.data)];
        }
        static std::size_t size_policy(std::int64_t n,std::size_t max,const char* error){
            detail::need(n>=0&&static_cast<std::uint64_t>(n)<=max,error);
            return static_cast<std::size_t>(n);
        }
        // Match the conservative work and native workspace policy of the
        // stack VM; register arena capacity adds further cumulative charges.
        void charge_codec(std::size_t input,std::size_t output,bool compress){
            detail::need(input<=vd::MaxBytes&&output<=vd::MaxBytes,"codec size limit exceeded");
            tick(1+input/(compress?16:64)+output/64);
            charge(compress?512*1024:192*1024);charge(output*4);
            charge_owner<std::vector<vd::Octet>>();
        }
        static std::size_t gzip_output_bound(std::size_t input){
            return std::min<std::size_t>(vd::MaxBytes,static_cast<std::size_t>(compressBound(static_cast<uLong>(input)))+32);
        }
        Cell compact_native(std::string_view name,const Cell* a){
            if(name=="bytesFromHex"||name=="asciiEncode"||name=="latin1Encode"||name=="utf8Encode"){
                const auto& t=text(a[0]);detail::need(t.size()<=vd::MaxText,"native text size exceeded");
                tick(1+t.size()/16);
                charge_owner<std::vector<vd::Octet>>();
                charge(name=="bytesFromHex"?t.size()/2:t.size());
                if(name=="bytesFromHex")return publish_bytes(vd::fromHex(t));
                if(name=="utf8Encode")return publish_bytes(vd::utf8Encode(t));
                return publish_bytes(vd::encode8(t,name=="asciiEncode"));
            }
            if(name=="bytesToHex"||name=="asciiDecode"||name=="latin1Decode"||name=="utf8Decode"){
                const auto& b=bytes(a[0]);b.validate();
                detail::need(b.size<=vd::MaxText,"native text size exceeded");tick(1+b.size/16);
                if(name=="bytesToHex"){
                    detail::need(b.size<=vd::MaxText/2&&b.size<=limits_.string_bytes/2,"hex text limit exceeded");
                    charge(b.size*2+1);return publish_native_text(vd::toHex(b));
                }
                detail::need(b.size<=limits_.string_bytes,"native text size exceeded");
                charge(name=="latin1Decode"?4*b.size+1:b.size+1);
                if(name=="utf8Decode")return publish_native_text(vd::utf8Decode(b));
                return publish_native_text(vd::decode8(b,name=="asciiDecode"));
            }
            if(name=="byteLength")return Cell::integer(static_cast<vd::I>(bytes(a[0]).size));
            if(name=="byteAt"){
                const auto& b=bytes(a[0]);const auto ix=a[1].as_int();
                detail::need(ix>=0&&static_cast<std::uint64_t>(ix)<b.size,"byte index out of bounds");
                return Cell::integer(b.at(static_cast<std::size_t>(ix)));
            }
            if(name=="packInts"){
                const auto& xs=list(a[0]).cells;
                detail::need(xs.size()<=vd::MaxCount&&xs.size()<=limits_.list_items,"packed count limit exceeded");
                tick(xs.size()*2+1);charge(xs.size()*sizeof(vd::I));charge(vd::Header+8*xs.size());
                charge_owner<std::vector<vd::Octet>>();
                std::vector<vd::I> input;input.reserve(xs.size());
                for(const auto& x:xs)input.push_back(x.as_int());
                return publish_packed(vd::pack(input));
            }
            if(name=="packedDeserialize"){
                const auto& b=bytes(a[0]);b.validate();tick(1+b.size/16);
                return publish_packed(vd::deserialize(b));
            }
            if(name=="packedSerialize"){
                const auto& p=packed(a[0]);
                detail::need(p.frame.size!=0,"missing packed frame");tick(1+p.frame.size/16);
                return publish_bytes(vd::serialize(p));
            }
            if(name=="packedCount")return Cell::integer(static_cast<vd::I>(packed(a[0]).count));
            if(name=="packedWidth")return Cell::integer(packed(a[0]).width);
            if(name=="packedAt")return Cell::integer(vd::packedAt(packed(a[0]),a[1].as_int()));
            if(name=="packedSum"||name=="packedSumSquares"||name=="packedVectorSum"||name=="packedVectorSumSquares"){
                const auto& p=packed(a[0]);tick(p.count+1);
                return Cell::integer(name=="packedSum"||name=="packedVectorSum"?vd::packedVectorSum(p):vd::packedVectorSumSquares(p));
            }
            if(name=="packedVectorAdd"){
                const auto& p=packed(a[0]);tick(p.count*3+1);
                charge(vd::Header+8*p.count);charge_owner<std::vector<vd::Octet>>();
                return publish_packed(vd::packedVectorAdd(p,packed(a[1])));
            }
            if(name=="packedDot"||name=="packedParallelDot"){
                const auto& p=packed(a[0]);tick(p.count*2+1);
                return Cell::integer(vd::packedDot(p,packed(a[1])));
            }
            if(name=="packedSumWhere"){
                const auto& p=packed(a[0]);tick(p.count*2+1);
                return Cell::integer(vd::columnarFilterSum(p,packed(a[1]),a[2].as_int(),a[3].as_int()).sum);
            }
            if(name=="simdBackend")return publish_native_text(std::string(vd::simdBackend()));
            if(name=="packedToList"){
                const auto& p=packed(a[0]);detail::need(p.count<=limits_.list_items,"collection length limit exceeded");
                tick(p.count*2+1);charge(p.count*(sizeof(vd::I)+sizeof(Cell)));
                auto input=vd::unpack(p);std::vector<Cell> values;values.reserve(input.size());
                for(auto n:input)values.push_back(Cell::integer(n));
                return publish_list(std::move(values));
            }
            if(name=="gzipCompress"||name=="gzipDecompress"){
                const auto& b=bytes(a[0]);b.validate();detail::need(b.size<=vd::MaxBytes,"gzip input size limit");
                if(name=="gzipCompress"){
                    const auto level=size_policy(a[1].as_int(),9,"gzip level limit");
                    charge_codec(b.size,gzip_output_bound(b.size),true);
                    return publish_bytes(vd::gzip(b,static_cast<int>(level)));
                }
                const auto cap=size_policy(a[1].as_int(),vd::MaxBytes,"gzip expansion limit");
                charge_codec(b.size,cap,false);
                return publish_bytes(vd::gunzip(b,static_cast<vd::I>(cap)));
            }
            if(name=="zstdCompress"||name=="zstdDecompress"){
                const auto& b=bytes(a[0]);b.validate();detail::need(b.size<=vd::MaxBytes,"zstd input size limit");
                if(name=="zstdCompress"){
                    const auto level=size_policy(a[1].as_int(),9,"zstd level limit");
                    detail::need(level>=1,"zstd level limit");
                    const auto out=std::min<std::size_t>(vd::MaxBytes,ZSTD_compressBound(b.size));
                    tick(1+b.size*(level+1)/16+out/64);
                    charge(32*1024*1024);charge(out*4);charge_owner<std::vector<vd::Octet>>();
                    return publish_bytes(vd::zstdCompress(b,static_cast<int>(level)));
                }
                const auto cap=size_policy(a[1].as_int(),vd::MaxBytes,"zstd expansion limit");
                tick(1+b.size/64+cap/64);charge(20*1024*1024);charge(cap*4);
                charge_owner<std::vector<vd::Octet>>();
                return publish_bytes(vd::zstdDecompress(b,static_cast<vd::I>(cap)));
            }
            if(name=="packPages"){
                const auto& p=packed(a[0]);
                const auto page=size_policy(a[1].as_int(),1024*1024,"page size limit");
                const auto cache=size_policy(a[2].as_int(),vd::MaxBytes,"page cache limit");
                const auto level=size_policy(a[3].as_int(),9,"gzip page level");
                detail::need(page>=4096&&page%p.width==0,"invalid page size");charge(512);
                for(std::size_t offset=0;offset<p.payload.size;offset+=page){
                    const auto n=std::min(page,p.payload.size-offset);
                    charge_codec(n,gzip_output_bound(n),true);charge(n+512);
                }
                return publish_paged(vd::PagedPacked(p,page,cache,static_cast<int>(level)));
            }
            if(name=="pagedCount")return Cell::integer(static_cast<vd::I>(paged(a[0]).count()));
            if(name=="pagedAt"){
                const auto& p=paged(a[0]);const auto ix=a[1].as_int();
                detail::need(ix>=0&&static_cast<std::uint64_t>(ix)<p.count(),"paged index out of bounds");
                charge_codec(p.page_bytes(),p.page_bytes(),false);charge(512);
                return Cell::integer(p.at(ix));
            }
            throw Error("unknown compact native");
        }
        Cell call_native(std::size_t id,const Cell* args,std::size_t argc){
            tick();
            detail::need(id<std::size(natives),"register VM invalid native index");
            const auto& spec=natives[id];
            const auto name=spec.name;
            detail::need(detail::supported_native(name),"register VM rejects native calls");
            detail::need(argc==spec.count,"native argument count mismatch");
            for(std::size_t i=0;i<argc;++i)
                detail::need(conforms(args[i],detail::kind(spec.params[i])),
                    spec.params[i]=="List[Int]"?"native expected List[Int]":"native argument type mismatch");
            if(name=="__v8_collectionFail")throw Error(vr::collection_error(args[0].as_int()));
            if(name=="__v8_recEmpty")return {-1,Kind::Record};
            if(name.rfind("__v8_recPush",0)==0)return push_record(args[0],args[1]);
            if(name.rfind("__v8_recGet",0)==0){
                const auto& r=record(args[0]);const auto i=args[1].as_int();
                detail::need(i>=0&&static_cast<std::uint64_t>(i)<r.cells.size(),"record field index out of bounds");
                auto value=r.cells[static_cast<std::size_t>(i)];
                detail::need(value.type==detail::kind(spec.result).scalar,"record field type mismatch");
                return value;
            }
            if(name=="sortedSearch"){
                Cell owner=args[0];owner.type=Kind::List;
                const auto& xs=list(owner).cells;
                const auto target=args[1].as_int();
                std::size_t n=1;for(auto k=xs.size();k>1;k>>=1)++n;
                tick(n);
                auto i=std::lower_bound(xs.begin(),xs.end(),target,[](Cell a,std::int64_t b){return a.as_int()<b;});
                return Cell::integer(i!=xs.end()&&i->as_int()==target?static_cast<std::int64_t>(i-xs.begin()):-1);
            }
            if(name!="sortInts"&&name!="parallelSquares"&&name!="binarySearch"&&name!="sortedInts"&&name!="topInts")
                return compact_native(name,args);
            const auto& xs=list(args[0]).cells;
            detail::need(xs.size()<=limits_.list_items,"native collection limit exceeded");
            auto less=[](Cell a,Cell b){return a.as_int()<b.as_int();};
            if(name=="sortInts"){
                std::size_t nlog=1;for(auto k=xs.size();k>1;k>>=1)++nlog;
                tick(static_cast<std::uint64_t>(xs.size())*nlog);
                charge(xs.size()*sizeof(Cell));std::vector<Cell> values(xs);
                std::sort(values.begin(),values.end(),less);checkpoint();
                return publish_list(std::move(values));
            }
            if(name=="parallelSquares"){
                tick(xs.size());
                charge(xs.size()*(2*sizeof(std::int64_t)+sizeof(Cell)));charge(4*sizeof(std::thread));
                std::vector<std::int64_t> input;input.reserve(xs.size());
                for(const auto& x:xs)input.push_back(x.as_int());
                auto squares=parallel_squares(input,input.size()<4096?1:4);
                std::vector<Cell> result;result.reserve(squares.size());
                for(auto n:squares)result.push_back(Cell::integer(n));
                checkpoint();return publish_list(std::move(result));
            }
            if(name=="binarySearch"||name=="sortedInts"){
                tick(xs.size());
                detail::need(std::is_sorted(xs.begin(),xs.end(),less),"binary search requires sorted collection");
                checkpoint();
                if(name=="sortedInts")return {args[0].data,Kind::Sorted};
                const auto target=args[1].as_int();
                auto i=std::lower_bound(xs.begin(),xs.end(),target,[](Cell a,std::int64_t b){return a.as_int()<b;});
                return Cell::integer(i!=xs.end()&&i->as_int()==target?static_cast<std::int64_t>(i-xs.begin()):-1);
            }
            if(name=="topInts"){
                const auto target=args[1].as_int();
                detail::need(target>=0&&target<=100000,"top-k count exceeds limit");
                const auto count=std::min(xs.size(),static_cast<std::size_t>(target));
                if(!count)return publish_list({});
                std::size_t nlog=1;for(auto k=count;k>1;k>>=1)++nlog;
                tick(static_cast<std::uint64_t>(xs.size())*nlog);
                charge(count*sizeof(Cell));
                std::vector<Cell> result;result.reserve(count);
                auto greater=[](Cell a,Cell b){return a.as_int()>b.as_int();};
                std::size_t k=0;
                for(auto value:xs){
                    if((++k&255u)==0)checkpoint();
                    if(result.size()<count){result.push_back(value);std::push_heap(result.begin(),result.end(),greater);}
                    else if(value.as_int()>result.front().as_int()){
                        std::pop_heap(result.begin(),result.end(),greater);result.back()=value;
                        std::push_heap(result.begin(),result.end(),greater);
                    }
                }
                std::sort(result.begin(),result.end(),greater);checkpoint();return publish_list(std::move(result));
            }
            throw Error("unknown register VM native");
        }
        Cell call(std::size_t id,const Cell* args,std::size_t argc){
            tick();const auto& fn=p_.functions_.at(id);
            detail::need(argc==fn.params.size(),"function argument count mismatch");
            for(std::size_t i=0;i<argc;++i)detail::need(conforms(args[i],fn.params[i]),"function argument type mismatch");
            detail::need(frames_<limits_.frame_depth&&frames_<256,"call depth limit exceeded");
            ++frames_;
            // Fixed register storage is charged cumulatively up front, rather
            // than pretending to have the stack VM's lazy vector allocation.
            charge((fn.locals+fn.max_height)*sizeof(Cell));
            std::vector<Cell> regs(fn.locals+fn.max_height);
            for(std::size_t i=0;i<argc;++i)regs[i]=args[i];
            std::size_t pc=0,height=0;
            struct FrameScope {
                std::size_t& frames;std::size_t& live;const std::size_t& height;
                ~FrameScope(){live-=height;--frames;}
            } frame_scope{frames_,live_,height};
            auto set_live=[&](std::size_t after){change_live(height,after);height=after;};
            std::vector<std::size_t> handlers;
            while(pc<fn.code.size()){
                try {
                const auto& ir=fn.code[pc++];tick();
                switch(ir.op){
                    case Op::PushInt:case Op::PushFloat:case Op::PushBool:case Op::PushUnit:case Op::Load:case Op::Dup:
                        set_live(ir.after);
                        regs[ir.dst]=ir.op==Op::PushInt?Cell::integer(ir.immediate):
                            ir.op==Op::PushFloat?Cell{ir.immediate,Kind::Float}:
                            ir.op==Op::PushBool?Cell::boolean(ir.immediate!=0):
                            ir.op==Op::PushUnit?Cell::unit():regs[ir.lhs];
                        if(ir.op==Op::Load)detail::need(regs[ir.dst].type!=Kind::Unset,"uninitialized or invalid local");
                        break;
                    case Op::PushString:
                        set_live(ir.after);regs[ir.dst]=make_text(p_.literals_.at(ir.target),false);break;
                    case Op::Store:regs[ir.dst]=regs[ir.lhs];set_live(ir.after);break;
                    case Op::Pop:set_live(ir.after);break;
                    case Op::Neg:
                        if(regs[ir.lhs].type==Kind::Int)
                            regs[ir.dst]=Cell::integer(detail::arithmetic(Op::Sub,0,regs[ir.lhs].data));
                        else {
                            detail::need(regs[ir.lhs].type==Kind::Float,"negation requires numeric value");
                            regs[ir.dst]=Cell::floating(-regs[ir.lhs].number());
                        }
                        break;
                    case Op::Not:regs[ir.dst]=Cell::boolean(!regs[ir.lhs].as_bool());break;
                    case Op::Add:case Op::Sub:case Op::Mul:case Op::Div:case Op::Mod:
                        set_live(ir.after);
                        regs[ir.dst]=ir.op==Op::Add&&regs[ir.lhs].type==Kind::String&&regs[ir.rhs].type==Kind::String?
                            concatenate(regs[ir.lhs],regs[ir.rhs]):detail::arithmetic(ir.op,regs[ir.lhs],regs[ir.rhs]);
                        break;
                    case Op::Eq:case Op::Ne:{
                        set_live(ir.after);
                        const auto a=regs[ir.lhs],b=regs[ir.rhs];
                        detail::need(printable(a)&&printable(b),"cannot compare opaque value");const bool matched=equal(a,b);
                        regs[ir.dst]=Cell::boolean(ir.op==Op::Eq?matched:!matched);break;
                    }
                    case Op::Lt:case Op::Le:case Op::Gt:case Op::Ge:{
                        set_live(ir.after);
                        auto a=regs[ir.lhs],b=regs[ir.rhs];
                        int c=0;
                        if(a.numeric()&&b.numeric())c=detail::compare_numeric(a,b);
                        else {
                            detail::need(a.type==Kind::String&&b.type==Kind::String,"expected comparable values");
                            c=compare_text(a,b);
                        }
                        regs[ir.dst]=Cell::boolean(ir.op==Op::Lt?c<0:ir.op==Op::Le?c<=0:ir.op==Op::Gt?c>0:c>=0);break;
                    }
                    case Op::Jmp:pc=ir.target;break;
                    case Op::Jf:case Op::Jt:{
                        set_live(ir.after);
                        if(regs[ir.lhs].as_bool()==(ir.op==Op::Jt))pc=ir.target;
                        break;
                    }
                    case Op::Call:case Op::Native:{
                        checkpoint();
                        set_live(ir.before-ir.argc);
                        // The caller register file is fixed and suspended:
                        // contiguous operand slots stay valid through calls.
                        const auto actual=ir.argc?regs.data()+ir.lhs:nullptr;
                        const auto result=ir.op==Op::Native?call_native(ir.target,actual,ir.argc):call(ir.target,actual,ir.argc);
                        set_live(ir.after);regs[ir.dst]=result;
                        checkpoint();break;
                    }
                    case Op::List:case Op::ListFlat:{
                        auto value=make_list(ir.argc?regs.data()+ir.lhs:nullptr,ir.argc,ir.op==Op::ListFlat);
                        set_live(ir.after);regs[ir.dst]=value;break;
                    }
                    case Op::Index:{
                        const auto i=regs[ir.rhs].as_int();const auto& cells=list(regs[ir.lhs]).cells;
                        detail::need(i>=0&&static_cast<std::uint64_t>(i)<cells.size(),"list index out of bounds");
                        const auto value=cells[static_cast<std::size_t>(i)];set_live(ir.after);regs[ir.dst]=value;break;
                    }
                    case Op::Len:{
                        const auto value=regs[ir.lhs];
                        std::size_t n=0;
                        if(value.type==Kind::String){const auto& str=text(value);tick(str.size()/64);n=utf8_len(str);}
                        else {detail::need(value.type==Kind::List,"len requires a list or string");n=list(value).cells.size();}
                        regs[ir.dst]=Cell::integer(static_cast<std::int64_t>(n));break;
                    }
                    case Op::Print:print(regs[ir.lhs]);regs[ir.dst]=Cell::unit();break;
                    case Op::Untrust:{
                        const auto value=regs[ir.lhs];
                        (void)text(value);
                        regs[ir.dst]={value.data,Kind::Untrusted};break;
                    }
                    case Op::Try:{
                        detail::need(height==0&&handlers.size()<32,"invalid exception handler stack");
                        if(handlers.size()==handlers.capacity()){
                            auto n=std::min<std::size_t>(32,std::max<std::size_t>(1,handlers.capacity()*2));
                            charge(n*sizeof(std::size_t));handlers.reserve(n);
                        }
                        handlers.push_back(ir.target);break;
                    }
                    case Op::EndTry:
                        detail::need(height==0&&!handlers.empty(),"invalid ENDTRY");handlers.pop_back();break;
                    case Op::Throw:{
                        auto code=regs[ir.lhs].as_int();set_live(ir.after);throw GuestThrow{code};
                    }
                    case Op::Ret:{
                        set_live(0);const auto result=regs[ir.lhs];
                        detail::need(conforms(result,fn.result),"function result type mismatch");
                        return result;
                    }
                    default:throw Error("invalid register VM instruction");
                }
                } catch(const GuestThrow& guest){
                    if(handlers.empty())throw;
                    pc=handlers.back();handlers.pop_back();
                    set_live(0);checkpoint();set_live(1);
                    regs[fn.locals]=Cell::integer(guest.code);
                }
            }
            throw Error("function ended without RET");
        }
    public:
        Machine(const Prepared& p,const Limits& limits,std::ostream* output):p_(p),limits_(limits),steps_(limits.steps),
            allocation_(limits.allocation_bytes),out_budget_(limits.output_bytes),output_(output),controlled_(limits.timeout_ms||limits.cancel){
            detail::need(limits.steps&&limits.frame_depth&&limits.stack_items&&limits.list_items&&
                limits.string_bytes&&limits.allocation_bytes&&limits.output_bytes,"limits must be positive");
            detail::need(limits.stack_items<=1'000'000&&limits.list_items<=1'000'000&&
                limits.string_bytes<=16'000'000,"invalid runtime limits");
            detail::need(limits.timeout_ms<=30000,"invalid execution timeout");
            if(limits.timeout_ms)deadline_=Clock::now()+std::chrono::milliseconds(limits.timeout_ms);
            checkpoint();charge(p.metadata_);
        }
        HostValue run(const std::vector<HostValue>& input,std::size_t* output_remaining){
            detail::need(input.size()==p_.functions_[0].params.size(),"host argument count mismatch");
            charge(input.size()*sizeof(Cell));
            std::vector<Cell> args;args.reserve(input.size());
            for(const auto& v:input)args.push_back(v.kind==HostValue::Kind::String?make_text(v.text,true):detail::from_host(v));
            auto result=call(0,args.data(),args.size());
            checkpoint();
            HostValue out;
            if(result.type==Kind::String){
                const auto& value=text(result);
                detail::need(value.size()<=out_budget_,"output budget exceeded");
                charge(value.size()+1);out.kind=HostValue::Kind::String;out.text=value;
            }else out=detail::to_host(result);
            checkpoint();if(output_remaining)*output_remaining=out_budget_;
            return out;
        }
    };
    Prepared()=default;
public:
    static Prepared prepare(const Program& p,const std::string& entry){
        try{vvm::verify(p);return lower(p,entry);}
        catch(const std::bad_alloc&){throw Error("runtime allocation failed");}
        catch(const std::length_error&){throw Error("runtime size limit exceeded");}
    }
    HostValue invoke_impl(const std::vector<HostValue>& args,const Limits& limits,
                          std::ostream* output,std::size_t* remaining)const{
        detail::need(!functions_.empty(),"invalid prepared register VM program");
        try{return Machine(*this,limits,output).run(args,remaining);}
        catch(const GuestThrow&){throw Error("uncaught guest exception");}
        catch(const vd::Error& e){throw Error(e.what());}
        catch(const std::bad_alloc&){throw Error("runtime allocation failed");}
        catch(const std::length_error&){throw Error("runtime size limit exceeded");}
    }
    HostValue invoke(const std::vector<HostValue>& args,const Limits& limits={})const{
        return invoke_impl(args,limits,nullptr,nullptr);
    }
    HostValue invoke(const std::vector<HostValue>& args,std::ostream& output,const Limits& limits={},
                     std::size_t* remaining=nullptr)const{
        return invoke_impl(args,limits,&output,remaining);
    }
    std::size_t instruction_count()const noexcept{return instructions_;}
    std::size_t function_count()const noexcept{return functions_.size();}
};
} // namespace vvm::register_vm
