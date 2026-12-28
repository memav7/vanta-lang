#include "vvm.hpp"
#include "async_pool.hpp"
#include <chrono>
#include "parallel.hpp"
#include "packed_kernels.hpp"
#include "simd.hpp"
#include "columnar.hpp"
#include "paged_data.hpp"
#include "fast_codec.hpp"
#include "float_text.hpp"
#include "numeric.hpp"
#include "record_value.hpp"
#include <algorithm>
#include <charconv>
#include <cmath>
#include <limits>
#include <memory>
#include <optional>
#include <queue>
#include <sstream>
#include <system_error>
#include <variant>

namespace vvm {
namespace {
// A discriminated payload replaces the previous simultaneously allocated
// scalar slots and shared pointers. Only list nodes carry list-depth metadata.
// The variant alternative is itself the runtime tag: opaque data cannot be
// reinterpreted as text or accidentally printed by a mismatched tag.
enum class Tag { Unit, Int, Float, Bool, String, Untrusted, List, Bytes, Packed, Paged, Sorted, Record };
struct ListData;
struct Value {
    using TextPtr=std::shared_ptr<const std::string>;
    struct UntrustedText { TextPtr value; };
    using ListPtr=std::shared_ptr<const ListData>;
    struct SortedPtr { ListPtr value; };
    using BytesPtr=std::shared_ptr<const vd::Bytes>;
    using PackedPtr=std::shared_ptr<const vd::Packed>;
    using PagedPtr=std::shared_ptr<const vd::PagedPacked>;
private:
    using Payload=std::variant<std::monostate,std::int64_t,double,bool,TextPtr,UntrustedText,ListPtr,BytesPtr,PackedPtr,PagedPtr,SortedPtr,vr::Record>;
    Payload payload_;
    template<class T> explicit Value(T p):payload_(std::move(p)) {}
public:
    Value()=default;
    Tag tag()const noexcept { return static_cast<Tag>(payload_.index()); }
    std::int64_t integer()const {return std::get<std::int64_t>(payload_);}
    double number()const {return std::get<double>(payload_);}
    bool boolean()const {return std::get<bool>(payload_);}
    const std::string& text()const {return *std::get<TextPtr>(payload_);}
    const TextPtr& text_owner()const{return std::get<TextPtr>(payload_);}
    const vr::Record& record()const{return std::get<vr::Record>(payload_);}
    const std::vector<Value>& list()const;
    const std::vector<Value>& sorted()const;
    Value as_sorted()const{return Value(SortedPtr{std::get<ListPtr>(payload_)});}
    std::size_t depth()const;
    std::uint16_t element_tags()const;
    const vd::Bytes& bytes()const {return *std::get<BytesPtr>(payload_);}
    const vd::Packed& packed()const {return *std::get<PackedPtr>(payload_);}
    const vd::PagedPacked& paged()const {return *std::get<PagedPtr>(payload_);}
    static Value Int(std::int64_t i) {return Value(i);}
    static Value Float(double f) { if (!std::isfinite(f)) throw Error("non-finite floating-point result");return Value(f);}
    static Value Bool(bool b) {return Value(b);}
    static Value Text(std::string s){return Value(std::make_shared<const std::string>(std::move(s)));}
    static Value SharedText(TextPtr ptr){need_text(ptr);return Value(std::move(ptr));}
    static void need_text(const TextPtr& ptr){if(!ptr)throw Error("invalid text owner");}
    static Value Record(vr::Record r){return Value(std::move(r));}
    Value untrusted()const{return Value(UntrustedText{std::get<TextPtr>(payload_)});}
    static Value List(std::vector<Value> values,std::size_t depth,std::uint16_t tags);
    static Value Bytes(vd::Bytes b){return Value(std::make_shared<const vd::Bytes>(std::move(b)));}
    static Value Packed(vd::Packed p){return Value(std::make_shared<const vd::Packed>(std::move(p)));}
    static Value Paged(vd::PagedPacked p){return Value(std::make_shared<const vd::PagedPacked>(std::move(p)));}
};
struct ListData {
    std::vector<Value> values;
    std::size_t depth;
    std::uint16_t tags;
    ListData(std::vector<Value> v,std::size_t d,std::uint16_t t):values(std::move(v)),depth(d),tags(t){}
};
inline const std::vector<Value>& Value::list()const{return std::get<ListPtr>(payload_)->values;}
inline const std::vector<Value>& Value::sorted()const{return std::get<SortedPtr>(payload_).value->values;}
inline std::size_t Value::depth()const{return tag()==Tag::List?std::get<ListPtr>(payload_)->depth:0;}
constexpr std::uint16_t tag_bit(Tag t){return std::uint16_t(1u<<static_cast<unsigned>(t));}
inline std::uint16_t Value::element_tags()const{return std::get<ListPtr>(payload_)->tags;}
inline Value Value::List(std::vector<Value> values,std::size_t depth,std::uint16_t tags){
    return Value(std::make_shared<const ListData>(std::move(values),depth,tags));
}
// Keep this check portable across standard-library implementations; the
// actual sizeof is exposed by value_cell_bytes() for reproducible diagnostics.
static_assert(sizeof(Value)<=48,"VM value cell unexpectedly large");
constexpr auto Imin=std::numeric_limits<std::int64_t>::min();
constexpr auto Imax=std::numeric_limits<std::int64_t>::max();
constexpr std::size_t MaxValueDepth=128;

void need(bool test, const char* message) { if (!test) throw Error(message); }
std::int64_t parse_int(const std::string& s) {
    std::int64_t n=0;
    auto r=std::from_chars(s.data(),s.data()+s.size(),n);
    need(r.ec==std::errc{} && r.ptr==s.data()+s.size(),"invalid integer operand");
    return n;
}
std::size_t parse_size(const std::string& s) {
    std::size_t n=0;
    auto r=std::from_chars(s.data(),s.data()+s.size(),n);
    need(r.ec==std::errc{} && r.ptr==s.data()+s.size(),"invalid size operand");
    return n;
}
double parse_float(const std::string& s) {
    double n=0;
    need(float_parse(s,n),"invalid float operand");
    return n;
}
int hex_digit(char c) {
    if (c>='0' && c<='9') return c-'0';
    if (c>='a' && c<='f') return c-'a'+10;
    if (c>='A' && c<='F') return c-'A'+10;
    throw Error("invalid encoded string");
}
// Strict Unicode scalar validation; count code points, not bytes.
std::size_t utf8_len(const std::string& text) {
    std::size_t count=0, pos=0;
    while (pos<text.size()) {
        auto c=static_cast<unsigned char>(text[pos++]);
        unsigned n=0, code=0, min=0;
        if (c<0x80) { ++count; continue; }
        if (c>=0xc2 && c<=0xdf) { n=1; code=c&0x1f; min=0x80; }
        else if (c>=0xe0 && c<=0xef) { n=2; code=c&0xf; min=0x800; }
        else if (c>=0xf0 && c<=0xf4) { n=3; code=c&0x7; min=0x10000; }
        else throw Error("invalid UTF-8 string");
        need(text.size()-pos>=n,"invalid UTF-8 string");
        for (unsigned i=0;i<n;++i) {
            auto b=static_cast<unsigned char>(text[pos++]);
            need((b&0xc0)==0x80,"invalid UTF-8 string");
            code=(code<<6)|(b&0x3f);
        }
        need(code>=min && code<=0x10ffff && !(code>=0xd800 && code<=0xdfff),"invalid UTF-8 string");
        ++count;
    }
    return count;
}
std::int64_t integer(const Value& v) { need(v.tag()==Tag::Int,"expected Int value"); return v.integer(); }
bool boolean(const Value& v) { need(v.tag()==Tag::Bool,"expected Bool value"); return v.boolean(); }
bool number(const Value& v) { return v.tag()==Tag::Int || v.tag()==Tag::Float; }
double as_double(const Value& v) { need(number(v),"expected numeric value"); return v.tag()==Tag::Float ? v.number() : static_cast<double>(v.integer()); }
std::int64_t add(std::int64_t a,std::int64_t b) {
    need((b<=0 || a<=Imax-b) && (b>=0 || a>=Imin-b),"integer overflow"); return a+b;
}
std::int64_t sub(std::int64_t a,std::int64_t b) {
    need((b>=0 || a<=Imax+b) && (b<=0 || a>=Imin+b),"integer overflow"); return a-b;
}
std::int64_t mul(std::int64_t a,std::int64_t b) {
    if (a>0) { if(b>0) need(a<=Imax/b,"integer overflow"); else if(b<0) need(b>=Imin/a,"integer overflow"); }
    else if(a<0) { if(b>0) need(a>=Imin/b,"integer overflow"); else if(b<0) need(a>=Imax/b,"integer overflow"); }
    return a*b;
}
std::int64_t mod(std::int64_t a,std::int64_t b) {
    need(b!=0,"division by zero");
    if (a==Imin && b==-1) return 0;
    auto r=a%b; if(r && ((r<0)!=(b<0))) r+=b; return r;
}
// Preserve mixed comparisons at and beyond double's exact integer range.
int cmp_int_double(std::int64_t a, double b) {
    constexpr double below=-9223372036854775808.0, above=9223372036854775808.0;
    if (b<below) return 1;
    if (b>=above) return -1;
    auto t=static_cast<std::int64_t>(b);
    if(a<t) return -1;
    if(a>t) return 1;
    auto exact=static_cast<double>(t);
    return exact<b ? -1 : exact>b ? 1 : 0;
}
int compare_numeric(const Value&a,const Value&b) {
    if(a.tag()==Tag::Int && b.tag()==Tag::Int) return a.integer()<b.integer()?-1:a.integer()>b.integer()?1:0;
    if(a.tag()==Tag::Int) return cmp_int_double(a.integer(),b.number());
    if(b.tag()==Tag::Int) return -cmp_int_double(b.integer(),a.number());
    return a.number()<b.number()?-1:a.number()>b.number()?1:0;
}
enum class Op : std::uint8_t { PUSHI, PUSHF, PUSHB, PUSHS, PUSHU, LOAD, STORE, LIST, INDEX, LEN, NEG, NOT, ADD, SUB, MUL, DIV, MOD, EQ, NE, LT, LE, GT, GE, JMP, JF, JT, CALL, RET, PRINT, UNTRUST, POP, DUP, LISTFLAT, TRY, ENDTRY, THROW, ASYNCMAP, ASYNCBEGIN, ASYNCEND, LOCAL_ARITH_STORE, LOCAL_ORDER_BRANCH };
struct Decoded {
    Op op;
    union {std::int64_t integer;double number;std::size_t index;} operand{};
    const std::string* text=nullptr; // immutable source operand, CALL/PUSHS only
};
Decoded decode_instruction(const Instr& ins) {
    static constexpr std::array names{"PUSHI", "PUSHF", "PUSHB", "PUSHS", "PUSHU", "LOAD", "STORE", "LIST", "INDEX", "LEN", "NEG", "NOT", "ADD", "SUB", "MUL", "DIV", "MOD", "EQ", "NE", "LT", "LE", "GT", "GE", "JMP", "JF", "JT", "CALL", "RET", "PRINT", "UNTRUST", "POP", "DUP", "LISTFLAT", "TRY", "ENDTRY", "THROW", "ASYNCMAP", "ASYNCBEGIN", "ASYNCEND"};
    auto found=std::find(names.begin(),names.end(),ins.op);
    need(found!=names.end(),"unknown instruction");
    Decoded d{static_cast<Op>(found-names.begin()),{},nullptr};
    auto one=[&]()->const std::string&{need(ins.args.size()==1,"missing or invalid operand");return ins.args[0];};
    switch(d.op){
        case Op::PUSHI:d.operand.integer=parse_int(one());break;
        case Op::PUSHF:d.operand.number=parse_float(one());break;
        case Op::PUSHB:{auto& v=one();need(v=="0"||v=="1","invalid boolean operand");d.operand.integer=v=="1";break;}
        case Op::PUSHS:case Op::ASYNCMAP:case Op::ASYNCBEGIN:d.text=&one();break;
        case Op::LOAD:case Op::STORE:case Op::LIST:case Op::LISTFLAT:case Op::JMP:case Op::JF:case Op::JT:case Op::TRY:
            d.operand.index=parse_size(one());break;
        case Op::CALL:need(ins.args.size()==2,"missing or invalid operand");d.text=&ins.args[0];d.operand.index=parse_size(ins.args[1]);break;
        default:need(ins.args.empty(),"unexpected operand");break;
    }
    return d;
}

using PreparedCode=std::map<std::string,std::vector<Decoded>>;

// Internal-only superinstructions: preserve every bytecode position and the
// three following opcodes. A guest may legitimately branch to the middle of
// a pattern; that entry always follows the ordinary interpreter path. Labels
// are added only after independent verification, never accepted by loader.
void specialize_locals(std::vector<Decoded>& code) {
    for(std::size_t i=0;i+3<code.size();++i) {
        if(code[i].op!=Op::LOAD || (code[i+1].op!=Op::LOAD && code[i+1].op!=Op::PUSHI))continue;
        const auto operation=code[i+2].op;
        const auto tail=code[i+3].op;
        if((operation==Op::ADD || operation==Op::SUB || operation==Op::MUL) && tail==Op::STORE)
            code[i].op=Op::LOCAL_ARITH_STORE;
        else if((operation==Op::LT || operation==Op::LE || operation==Op::GT || operation==Op::GE)
                && (tail==Op::JF || tail==Op::JT))
            code[i].op=Op::LOCAL_ORDER_BRANCH;
    }
}

// Guest exceptions are typed Int codes only. Host/runtime traps (including
// overflow, fuel, allocation and cancellation) never enter guest handlers.
struct GuestThrow { std::int64_t code; };
class Machine {
    const Program& program;
    const PreparedCode& prepared;
    std::ostream& output;
    Limits lim;
    std::uint64_t steps;
    std::size_t budget, out_budget, live_stack=0, frames=0;
    using Clock=std::chrono::steady_clock;
    Clock::time_point deadline=Clock::time_point::max();
    unsigned poll_counter=0;
    bool controlled=false;
    const std::atomic<bool>* scope_cancel=nullptr;

    void checkpoint() {
        if(!controlled)return;
        if((scope_cancel && scope_cancel->load(std::memory_order_relaxed)) ||
           (lim.cancel && lim.cancel->load(std::memory_order_relaxed)) ||
           (lim.timeout_ms && Clock::now()>=deadline))
            throw Cancelled("execution cancelled or deadline exceeded");
    }
    void tick(std::uint64_t n=1) {
        need(n<=steps,"execution step budget exceeded");
        steps-=n;
        if(controlled && (++poll_counter & 255u)==0)checkpoint();
    }
    void charge(std::size_t n) {
        need(n<=budget,"allocation budget exceeded");
        budget-=n;
    }
    template<class T> void charge_array(std::size_t n) {
        need(n<=budget/sizeof(T),"allocation budget exceeded");
        budget-=n*sizeof(T);
    }
    // Charge shared-object allocation before constructing the payload.
    Value string_value(std::string s) {
        need(s.size()<=lim.string_bytes,"string byte limit exceeded");
        charge(sizeof(std::string)+2*sizeof(void*));
        return Value::Text(std::move(s));
    }
    Value decode(const std::string& hex) {
        if(hex=="-") return string_value({});
        need(!hex.empty() && !(hex.size()%2),"invalid encoded string");
        const auto n=hex.size()/2;
        need(n<=lim.string_bytes,"string byte limit exceeded");
        charge(n+1);
        std::string s; s.reserve(n);
        for(std::size_t i=0;i<hex.size();i+=2)
            s.push_back(static_cast<char>((hex_digit(hex[i])<<4)|hex_digit(hex[i+1])));
        utf8_len(s);
        return string_value(std::move(s));
    }
    Value list_value(std::vector<Value> values) {
        need(values.size()<=lim.list_items,"collection length limit exceeded");
        std::size_t depth=1;std::uint16_t tags=0;
        for (const auto& i:values) { depth=std::max(depth,i.depth()+1);tags|=tag_bit(i.tag()); }
        need(depth<=MaxValueDepth,"value nesting limit exceeded");
        charge(sizeof(ListData)+2*sizeof(void*));
        return Value::List(std::move(values),depth,tags);
    }
    bool conforms(const Value& v, std::string_view t) {
        tick();
        if(t=="Int") return v.tag()==Tag::Int;
        if(t=="Float") return v.tag()==Tag::Float;
        if(t=="Bool") return v.tag()==Tag::Bool;
        if(t=="Unit") return v.tag()==Tag::Unit;
        if(t=="String") return v.tag()==Tag::String;
        if(t=="UntrustedString") return v.tag()==Tag::Untrusted;
        if(t=="Bytes")return v.tag()==Tag::Bytes;
        if(t=="PackedInts")return v.tag()==Tag::Packed;
        if(t=="PagedPacked")return v.tag()==Tag::Paged;
        if(t=="SortedInts")return v.tag()==Tag::Sorted;
        if(t=="RecordValue")return v.tag()==Tag::Record;
        if(t.size()>6 && t.compare(0,5,"List[")==0 && t.back()==']') {
            if(v.tag()!=Tag::List) return false;
            const auto elt=t.substr(5,t.size()-6);
            // Immutable list records its exact direct-child tag set at
            // construction. Flat signatures validate in O(1); retain the
            // same successful-path step budget charge as the old scan.
            static constexpr std::array<std::string_view,12> tags{
                "Unit","Int","Float","Bool","String","UntrustedString","",
                "Bytes","PackedInts","PagedPacked","SortedInts","RecordValue"};
            for(std::size_t i=0;i<tags.size();++i) if(!tags[i].empty()&&elt==tags[i]){
                if((v.element_tags() & ~tag_bit(static_cast<Tag>(i)))!=0)return false;
                tick(v.list().size());return true;
            }
            for(const auto& x:v.list()) if(!conforms(x,elt)) return false;
            return true;
        }
        return false;
    }
    bool printable(const Value& v) {
        tick();
        if(v.tag()==Tag::Untrusted || v.tag()==Tag::Bytes || v.tag()==Tag::Packed || v.tag()==Tag::Paged || v.tag()==Tag::Sorted || v.tag()==Tag::Record) return false;
        if(v.tag()==Tag::List) for(auto& x:v.list()) if(!printable(x)) return false;
        return true;
    }
    bool equal(const Value& a,const Value& b) {
        tick();
        if(number(a) && number(b)) return compare_numeric(a,b)==0;
        need(a.tag()==b.tag(),"equality type mismatch");
        switch(a.tag()) {
            case Tag::Unit:return true;
            case Tag::Int:return a.integer()==b.integer();
            case Tag::Float:return a.number()==b.number();
            case Tag::Bool:return a.boolean()==b.boolean();
            case Tag::String:tick(std::min(a.text().size(),b.text().size())/64);return a.text()==b.text();
            case Tag::List:
                if(a.list().size()!=b.list().size()) return false;
                for(std::size_t i=0;i<a.list().size();++i) if(!equal((a.list())[i],(b.list())[i])) return false;
                return true;
            case Tag::Untrusted:case Tag::Bytes:case Tag::Packed:case Tag::Paged:case Tag::Sorted:case Tag::Record:throw Error("cannot compare opaque value");
        }
        throw Error("unknown runtime value");
    }
    int ordered(const Value&a,const Value&b) {
        if(number(a)&&number(b)) return compare_numeric(a,b);
        need(a.tag()==Tag::String && b.tag()==Tag::String,"expected comparable values");
        tick(std::min(a.text().size(),b.text().size())/64);return a.text()<b.text()?-1:a.text()>b.text()?1:0;
    }
    std::size_t length(const Value& v) {
        if(v.tag()==Tag::List)return v.list().size();
        if(v.tag()==Tag::String){tick(v.text().size()/64);return utf8_len(v.text());}
        throw Error("len requires a list or string");
    }
    Value arithmetic(Op op,const Value&a,const Value&b) {
        if(op==Op::ADD && a.tag()==Tag::String && b.tag()==Tag::String) {
            auto x=a.text().size(), y=b.text().size();
            need(x<=lim.string_bytes && y<=lim.string_bytes-x,"string byte limit exceeded");
            charge(x+y+1);
            std::string text; text.reserve(x+y); text.append(a.text());text.append(b.text());
            return string_value(std::move(text));
        }
        need(number(a)&&number(b),"expected numeric operands");
        if(op==Op::MOD) return Value::Int(mod(integer(a),integer(b)));
        if(op==Op::DIV) {
            if(a.tag()==Tag::Int && b.tag()==Tag::Int){need(b.integer()!=0,"division by zero");return Value::Float(vn::int_div(a.integer(),b.integer()));}
            auto y=as_double(b); need(y!=0,"division by zero"); return Value::Float(as_double(a)/y);
        }
        if(a.tag()==Tag::Int && b.tag()==Tag::Int) {
            if(op==Op::ADD)return Value::Int(add(a.integer(),b.integer()));
            if(op==Op::SUB)return Value::Int(sub(a.integer(),b.integer()));
            if(op==Op::MUL)return Value::Int(mul(a.integer(),b.integer()));
        } else {
            auto x=as_double(a), y=as_double(b);
            if(op==Op::ADD)return Value::Float(x+y);
            if(op==Op::SUB)return Value::Float(x-y);
            if(op==Op::MUL)return Value::Float(x*y);
        }
        throw Error("unknown arithmetic instruction");
    }
    void append(std::string& buffer,const std::string& piece) {
        need(buffer.size()<=out_budget && piece.size()<=out_budget-buffer.size(),"output budget exceeded");
        charge(piece.size()+1);
        buffer.append(piece);
    }
    void render(std::string& buffer,const Value& v) {
        tick();
        switch(v.tag()) {
            case Tag::Unit:append(buffer,"unit");break;
            case Tag::Int:append(buffer,std::to_string(v.integer()));break;
            case Tag::Float:append(buffer,float_text(v.number()));break;
            case Tag::Bool:append(buffer,v.boolean()?"true":"false");break;
            case Tag::String:append(buffer,v.text());break;
            case Tag::List: {
                append(buffer,"[");
                bool first=true;
                for(auto& x:v.list()) { if(!first)append(buffer,", "); render(buffer,x); first=false; }
                append(buffer,"]");break;
            }
            case Tag::Untrusted:case Tag::Bytes:case Tag::Packed:case Tag::Paged:case Tag::Sorted:case Tag::Record:throw Error("cannot print opaque or untrusted value");
        }
    }
    void print(const Value& v) {
        need(printable(v),"cannot print opaque or untrusted value");
        std::string result;render(result,v);append(result,"\n");
        out_budget-=result.size();output<<result;
        need(static_cast<bool>(output),"output write failed");
    }
    // Native allocation charges are cumulative conservative estimates. They
    // include temporary payload buffers and metadata; they are deliberately
    // not claims about the allocator's actual RSS or zlib's platform internals.
    template<class T> void charge_owner(){charge(sizeof(T)+2*sizeof(void*));}
    void charge_bytes_owner(){charge_owner<vd::Bytes>();charge_owner<std::vector<vd::Octet>>();}
    static std::size_t size_policy(std::int64_t n,std::size_t max,const char* error){
        need(n>=0 && static_cast<std::uint64_t>(n)<=max,error);
        return static_cast<std::size_t>(n);
    }
    // zlib uses bounded workspaces and 64 KiB stack chunks. Charge geometric
    // output growth and a conservative workspace allowance before any native
    // codec operation, including transient per-page compression.
    void charge_codec(std::size_t input,std::size_t output,bool compress) {
        need(input<=vd::MaxBytes && output<=vd::MaxBytes,"codec size limit exceeded");
        tick(1+input/(compress?16:64)+output/64);
        charge(compress?512*1024:192*1024);
        charge(output*4);charge_owner<std::vector<vd::Octet>>();
    }
    static std::size_t gzip_output_bound(std::size_t input) {
        // compressBound uses the default zlib parameters (as vd::gzip does);
        // leave room for the GZIP wrapper and cap at the runtime policy.
        return std::min<std::size_t>(vd::MaxBytes,static_cast<std::size_t>(compressBound(static_cast<uLong>(input)))+32);
    }
    Value compact_native(std::string_view name,const Value* a) {
        if(name=="bytesFromHex" || name=="asciiEncode" || name=="latin1Encode" || name=="utf8Encode") {
            const auto& text=a[0].text();need(text.size()<=vd::MaxText,"native text size exceeded");
            tick(1+text.size()/16);charge_bytes_owner();
            charge(name=="bytesFromHex"?text.size()/2:text.size());
            if(name=="bytesFromHex")return Value::Bytes(vd::fromHex(text));
            if(name=="utf8Encode")return Value::Bytes(vd::utf8Encode(text));
            return Value::Bytes(vd::encode8(text,name=="asciiEncode"));
        }
        if(name=="bytesToHex" || name=="asciiDecode" || name=="latin1Decode" || name=="utf8Decode") {
            const auto& b=a[0].bytes();vd::validateByteView(b);
            need(b.size<=vd::MaxText,"native text size exceeded");
            tick(1+b.size/16);
            if(name=="bytesToHex"){
                need(b.size<=vd::MaxText/2 && b.size<=lim.string_bytes/2,"hex text limit exceeded");
                charge(b.size*2+1);return string_value(vd::toHex(b));
            }
            need(b.size<=lim.string_bytes,"native text size exceeded");
            // Latin-1 may grow to two UTF-8 bytes per input byte; charge
            // geometric string capacity before decoding.
            charge(name=="latin1Decode"?4*b.size+1:b.size+1);
            if(name=="utf8Decode")return string_value(vd::utf8Decode(b));
            return string_value(vd::decode8(b,name=="asciiDecode"));
        }
        if(name=="byteLength")return Value::Int(static_cast<vd::I>(a[0].bytes().size));
        if(name=="byteAt"){
            const auto& b=a[0].bytes();
            need(a[1].integer()>=0 && static_cast<std::uint64_t>(a[1].integer())<b.size,"byte index out of bounds");
            return Value::Int(b.at(static_cast<std::size_t>(a[1].integer())));
        }
        if(name=="packInts") {
            const auto& xs=a[0].list();need(xs.size()<=vd::MaxCount && xs.size()<=lim.list_items,"packed count limit exceeded");
            tick(xs.size()*2+1);
            charge_array<vd::I>(xs.size());
            charge(vd::Header+8*xs.size());charge_owner<std::vector<vd::Octet>>();charge_owner<vd::Packed>();
            std::vector<vd::I> input;input.reserve(xs.size());
            for(const auto& x:xs)input.push_back(x.integer());
            return Value::Packed(vd::pack(input));
        }
        if(name=="packedDeserialize") {
            const auto& b=a[0].bytes();vd::validateByteView(b);tick(1+b.size/16);
            charge_owner<vd::Packed>();
            auto p=vd::deserialize(b);
            // The wire validator enforces MaxCount; the separate list-item
            // limit applies only when materializing a general VM list.
            return Value::Packed(std::move(p));
        }
        if(name=="packedSerialize") {
            const auto& p=a[0].packed();charge_owner<vd::Bytes>();
            // All VM-created packed values retain their validated wire frame;
            // serializing returns a shared reference, but validating the
            // public native Packed metadata rechecks the wire CRC. Charge its
            // proportional work just as we charge packedDeserialize.
            need(p.frame.size!=0,"missing packed frame");
            tick(1+p.frame.size/16);
            return Value::Bytes(vd::serialize(p));
        }
        if(name=="packedCount")return Value::Int(static_cast<vd::I>(a[0].packed().count));
        if(name=="packedWidth")return Value::Int(a[0].packed().width);
        if(name=="packedAt")return Value::Int(vd::packedAt(a[0].packed(),a[1].integer()));
        if(name=="packedSum" || name=="packedSumSquares" || name=="packedVectorSum" || name=="packedVectorSumSquares"){
            const auto& p=a[0].packed();tick(p.count+1);
            return Value::Int(name=="packedSum"||name=="packedVectorSum"?vd::packedVectorSum(p):vd::packedVectorSumSquares(p));
        }
        if(name=="packedVectorAdd"){
            const auto& p=a[0].packed();tick(p.count*3+1);
            charge(vd::Header+8*p.count);charge_owner<std::vector<vd::Octet>>();charge_owner<vd::Packed>();
            return Value::Packed(vd::packedVectorAdd(p,a[1].packed()));
        }
        if(name=="packedDot" || name=="packedParallelDot"){
            const auto& p=a[0].packed();tick(p.count*2+1);
            return Value::Int(vd::packedDot(p,a[1].packed()));
        }
        if(name=="packedSumWhere"){
            const auto& p=a[0].packed();tick(p.count*2+1);
            return Value::Int(vd::columnarFilterSum(p,a[1].packed(),a[2].integer(),a[3].integer()).sum);
        }
        if(name=="simdBackend")return string_value(std::string(vd::simdBackend()));
        if(name=="packedToList") {
            const auto& p=a[0].packed();
            need(p.count<=lim.list_items,"collection length limit exceeded");tick(p.count*2+1);
            charge_array<vd::I>(p.count);charge_array<Value>(p.count);
            auto input=vd::unpack(p);std::vector<Value> values;values.reserve(input.size());
            for(auto n:input)values.push_back(Value::Int(n));
            return list_value(std::move(values));
        }
        if(name=="gzipCompress" || name=="gzipDecompress"){
            const auto& b=a[0].bytes();vd::validateByteView(b);
            need(b.size<=vd::MaxBytes,"gzip input size limit");
            if(name=="gzipCompress"){
                const auto level=size_policy(a[1].integer(),9,"gzip level limit");
                charge_codec(b.size,gzip_output_bound(b.size),true);charge_owner<vd::Bytes>();
                return Value::Bytes(vd::gzip(b,static_cast<int>(level)));
            }
            const auto cap=size_policy(a[1].integer(),vd::MaxBytes,"gzip expansion limit");
            charge_codec(b.size,cap,false);charge_owner<vd::Bytes>();
            return Value::Bytes(vd::gunzip(b,static_cast<vd::I>(cap)));
        }
        if(name=="zstdCompress" || name=="zstdDecompress"){
            const auto& b=a[0].bytes();vd::validateByteView(b);
            need(b.size<=vd::MaxBytes,"zstd input size limit");
            if(name=="zstdCompress"){
                const auto level=size_policy(a[1].integer(),9,"zstd level limit");
                need(level>=1,"zstd level limit");
                const auto out=std::min<std::size_t>(vd::MaxBytes,ZSTD_compressBound(b.size));
                tick(1+b.size*(level+1)/16+out/64); 
                // Conservatively budget the single-threaded libzstd level 1-9
                // workspace and bounded geometric output growth before launch.
                charge(32*1024*1024);charge(out*4);charge_bytes_owner();
                return Value::Bytes(vd::zstdCompress(b,static_cast<int>(level)));
            }
            const auto cap=size_policy(a[1].integer(),vd::MaxBytes,"zstd expansion limit");
            tick(1+b.size/64+cap/64);
            charge(20*1024*1024);charge(cap*4);charge_bytes_owner();
            return Value::Bytes(vd::zstdDecompress(b,static_cast<vd::I>(cap)));
        }
        if(name=="packPages") {
            const auto& p=a[0].packed();
            auto page=size_policy(a[1].integer(),1024*1024,"page size limit");
            auto cache=size_policy(a[2].integer(),vd::MaxBytes,"page cache limit");
            auto level=size_policy(a[3].integer(),9,"gzip page level");
            need(page>=4096 && page%p.width==0,"invalid page size");
            charge_owner<vd::PagedPacked>();charge(512); // private state/control blocks
            // Independently compressed pages can temporarily allocate both
            // compressed and raw buffers. Charge every page before construction
            // (even incompressible fallback pages and oversized cache limits).
            for(std::size_t offset=0;offset<p.payload.size;offset+=page){
                auto n=std::min(page,p.payload.size-offset);
                charge_codec(n,gzip_output_bound(n),true);
                charge(n+512);
            }
            return Value::Paged(vd::PagedPacked(p,page,cache,static_cast<int>(level)));
        }
        if(name=="pagedCount")return Value::Int(static_cast<vd::I>(a[0].paged().count()));
        if(name=="pagedAt") {
            const auto& p=a[0].paged();
            // Precharge worst-case cache miss; charges are not refunded for
            // cache hits, preventing amplification by adversarial access.
            need(a[1].integer()>=0 && static_cast<std::uint64_t>(a[1].integer())<p.count(),"paged index out of bounds");
            charge_codec(p.page_bytes(),p.page_bytes(),false);charge(512);
            return Value::Int(p.at(a[1].integer()));
        }
        throw Error("unknown compact native");
    }
    Value native(const std::string& name,const Value* args) {
        if(name=="__v8_collectionFail")throw Error(vr::collection_error(args[0].integer()));
        if(name=="__v8_recEmpty") return Value::Record(vr::Record{});
        if(name.rfind("__v8_recPush",0)==0) {
            const auto& r=args[0].record();
            need(r.size()<vr::max_fields,"record bounds exceeded");
            tick(r.size()+1);
            charge_array<vr::Field>(r.size()+1);
            charge_owner<vr::Node>();
            const auto& x=args[1];
            if(name=="__v8_recPushInt")return Value::Record(r.push(x.integer()));
            if(name=="__v8_recPushBool")return Value::Record(r.push(x.boolean()));
            if(name=="__v8_recPushFloat")return Value::Record(r.push(x.number()));
            if(name=="__v8_recPushString")return Value::Record(r.push(x.text_owner()));
            if(name=="__v8_recPushRecord"){
                // Empty nested record may allocate its own explicit node.
                if(x.record().size()==0)charge_owner<vr::Node>();
                return Value::Record(r.push(x.record()));
            }
            throw Error("unknown record operation");
        }
        if(name.rfind("__v8_recGet",0)==0) {
            const auto& r=args[0].record();const auto i=args[1].integer();
            if(name=="__v8_recGetInt")return Value::Int(r.get<std::int64_t>(i));
            if(name=="__v8_recGetBool")return Value::Bool(r.get<bool>(i));
            if(name=="__v8_recGetFloat")return Value::Float(r.get<double>(i));
            if(name=="__v8_recGetString")return Value::SharedText(r.get<vr::String>(i));
            if(name=="__v8_recGetRecord")return Value::Record(r.get<vr::Record>(i));
            throw Error("unknown record operation");
        }
        if(name=="sortedInts"){
            const auto& xs=args[0].list();
            tick(xs.size());
            need(std::is_sorted(xs.begin(),xs.end(),[](const Value& a,const Value& b){return a.integer()<b.integer();}),"binary search requires sorted collection");
            return args[0].as_sorted();
        }
        if(name=="sortedSearch"){
            const auto& xs=args[0].sorted();
            const auto target=integer(args[1]);
            std::size_t n=1;for(auto k=xs.size();k>1;k>>=1)++n;
            tick(n);
            auto i=std::lower_bound(xs.begin(),xs.end(),target,[](const Value&a,std::int64_t b){return a.integer()<b;});
            return Value::Int(i!=xs.end()&&i->integer()==target?static_cast<std::int64_t>(i-xs.begin()):-1);
        }
        if(name!="sortInts" && name!="parallelSquares" && name!="binarySearch" && name!="topInts")
            return compact_native(name,args);
        const auto& xs=args[0].list();
        need(xs.size()<=lim.list_items,"native collection limit exceeded");
        if(name=="sortInts") {
            // Bound native work as well as bytecode instructions. The multiplier
            // conservatively approximates n log n comparison work.
            std::size_t k=xs.size(), nlog=1;
            while(k>1){k>>=1;++nlog;}
            tick(static_cast<std::uint64_t>(xs.size())*nlog);
            charge_array<Value>(xs.size());
            std::vector<Value> sorted(xs);
            std::sort(sorted.begin(),sorted.end(),[](const Value&a,const Value&b){return a.integer()<b.integer();});
            return list_value(std::move(sorted));
        }
        if(name=="parallelSquares") {
            tick(xs.size());
            charge_array<std::int64_t>(xs.size());
            charge_array<std::int64_t>(xs.size());
            charge_array<Value>(xs.size());
            // Account for data buffers plus bounded worker handle allocation;
            // actual operating-system thread stack/RSS is outside this model.
            charge_array<std::thread>(4);
            std::vector<std::int64_t> input;
            input.reserve(xs.size());
            for(const auto& x:xs) input.push_back(x.integer());
            auto squares=parallel_squares(input,input.size()<4096?1:4);
            std::vector<Value> result;
            result.reserve(squares.size());
            for(auto v:squares) result.push_back(Value::Int(v));
            return list_value(std::move(result));
        }
        auto target=integer(args[1]);
        if(name=="binarySearch") {
            tick(xs.size());
            auto cmp=[](const Value&a,const Value&b){return a.integer()<b.integer();};
            need(std::is_sorted(xs.begin(),xs.end(),cmp),"binary search requires sorted collection");
            auto i=std::lower_bound(xs.begin(),xs.end(),target,[](const Value&a,std::int64_t b){return a.integer()<b;});
            return Value::Int(i!=xs.end() && i->integer()==target?static_cast<std::int64_t>(i-xs.begin()):-1);
        }
        if(name=="topInts") {
            need(target>=0 && target<=100000,"top-k count exceeds limit");
            auto count=std::min<std::size_t>(xs.size(),static_cast<std::size_t>(target));
            if(count==0)return list_value({});
            std::size_t k=count,nlog=1;while(k>1){k>>=1;++nlog;}
            tick(static_cast<std::uint64_t>(xs.size())*nlog);
            charge_array<std::int64_t>(count);charge_array<Value>(count);
            std::vector<std::int64_t> tmp;tmp.reserve(count);
            for(auto& x:xs) {
                if(tmp.size()<count){tmp.push_back(x.integer());std::push_heap(tmp.begin(),tmp.end(),std::greater<std::int64_t>());}
                else if(x.integer()>tmp.front()) {
                    std::pop_heap(tmp.begin(),tmp.end(),std::greater<std::int64_t>());
                    tmp.back()=x.integer();std::push_heap(tmp.begin(),tmp.end(),std::greater<std::int64_t>());
                }
            }
            std::sort(tmp.begin(),tmp.end(),std::greater<std::int64_t>());
            std::vector<Value> result;result.reserve(count);
            for(auto x:tmp)result.push_back(Value::Int(x));
            return list_value(std::move(result));
        }
        throw Error("unknown native");
    }
    struct AsyncWork {
        std::shared_ptr<std::vector<Value>> output;
        vd::AsyncPool::Batch batch;
        std::size_t& stack_limit;
        std::size_t reserved=0;
        explicit AsyncWork(std::size_t& limit):stack_limit(limit){}
        ~AsyncWork(){batch.cancel();stack_limit+=reserved;}
    };
    std::unique_ptr<AsyncWork> start_async(const std::string& name,const Value& input,bool overlap) {
        need(conforms(input,"List[Int]"),"async input must be List[Int]");
        const auto n=input.list().size();
        need(n<=32,"async batch exceeds 32 jobs");
        checkpoint();
        charge(sizeof(AsyncWork)+sizeof(std::vector<Value>)+2*sizeof(void*));
        auto handle=std::make_unique<AsyncWork>(lim.stack_items);
        charge_array<Value>(n);
        handle->output=std::make_shared<std::vector<Value>>(n);
        if(!n)return handle;
        // Reserve cumulative budget; leave half the remaining fuel and memory
        // for the continuation. While overlapping, also reserve no more than
        // half the currently free live stack slots for the concurrent children.
        auto share=lim;
        share.steps=steps/(2*n);
        share.allocation_bytes=budget/(2*n);
        share.stack_items=(lim.stack_items-live_stack)/((overlap?2:1)*n);
        share.frame_depth=std::min(lim.frame_depth,std::size_t(256))-frames;
        need(share.steps&&share.allocation_bytes&&share.stack_items&&share.frame_depth,
             "insufficient async execution budget");
        steps-=share.steps*n;budget-=share.allocation_bytes*n;
        handle->reserved=share.stack_items*n;
        lim.stack_items-=handle->reserved;
        auto out=handle->output;
        auto absolute_deadline=deadline;
        try {
            // The snapshot's immutable owner and output are captured by
            // value; the frame joins all callbacks before it is destroyed.
            handle->batch=vd::guestAsyncPool().submit(n,
                [this,share,input,out,name,absolute_deadline](std::size_t i,const std::atomic<bool>& cancelled){
                    std::ostringstream discard;
                    Machine child(program,prepared,0,discard,share);
                    child.deadline=absolute_deadline;
                    child.scope_cancel=&cancelled;child.controlled=true;
                    child.checkpoint();
                    Value arg=input.list()[i];
                    (*out)[i]=child.call(name,&arg,1);
                    child.checkpoint();
                });
        }catch(const std::exception&){throw Error("async scheduler admission failed");}
        return handle;
    }
    Value finish_async(std::unique_ptr<AsyncWork> handle) {
        need(handle!=nullptr,"no live async scope");
        const auto ok=handle->batch.join([&]{checkpoint();});
        need(ok,"async task failed");
        auto values=std::move(*handle->output);
        handle.reset(); // restore parent's stack lease before pushing result
        return list_value(std::move(values));
    }
    Value async_map(const std::string& name,const Value& input) {
        return finish_async(start_async(name,input,false));
    }

    Value call(const std::string& name,Value* args,std::size_t argc) {
        tick();
        auto found=program.functions.find(name);
        if(found==program.functions.end()) {
            const auto* spec=find_native(name);need(spec,"unknown function");
            need(argc==spec->count,"native argument count mismatch");
            for(std::size_t i=0;i<argc;++i)
                need(conforms(args[i],spec->params[i]),spec->params[i]=="List[Int]"?"native expected List[Int]":"native argument type mismatch");
            return native(name,args);
        }
        const auto& fn=found->second;
        need(argc==fn.argc && fn.params.size()==fn.argc && fn.locals>=fn.argc,"function argument count mismatch");
        for(std::size_t i=0;i<argc;++i)need(conforms(args[i],fn.params[i]),"function argument type mismatch");
        need(frames<lim.frame_depth && frames<256,"call depth limit exceeded");
        ++frames;
        charge_array<std::optional<Value>>(fn.locals);
        // Small local tables require no heap allocation. Preserve the original
        // logical allocation charge and the definite-assignment state.
        std::array<std::optional<Value>,4> inline_local;
        std::vector<std::optional<Value>> large_local;
        if(fn.locals>inline_local.size())large_local.resize(fn.locals);
        auto* local=fn.locals>inline_local.size()?large_local.data():inline_local.data();
        for(std::size_t i=0;i<argc;++i)local[i]=std::move(args[i]);
        std::vector<Value> stack;
        struct FrameScope {
            std::size_t& frames;std::size_t& live;
            const std::vector<Value>& values;
            ~FrameScope(){live-=values.size();--frames;}
        } frame_scope{frames,live_stack,stack};
        std::vector<std::size_t> handlers;
        // Frame-local linear scope. Destruction on any fatal/guest trap
        // cancels queued callbacks and joins active children.
        std::unique_ptr<AsyncWork> pending_async;
        auto push=[&](Value v) {
            need(live_stack<lim.stack_items,"operand stack limit exceeded");
            if(stack.size()==stack.capacity()) {
                auto size=std::min(lim.stack_items, std::max<std::size_t>(1,stack.capacity()*2));
                need(size>stack.size(),"operand stack limit exceeded");
                charge_array<Value>(size);stack.reserve(size);
            }
            stack.push_back(std::move(v));++live_stack;
        };
        auto pop=[&]() {
            need(!stack.empty(),"operand stack underflow");
            Value value=std::move(stack.back());stack.pop_back();--live_stack;return value;
        };
        std::size_t pc=0;
        const auto& code=prepared.at(name);
        while(pc<code.size()) {
            try {
            const auto& ins=code[pc++];auto op=ins.op;tick();
            if(op==Op::LOCAL_ARITH_STORE || op==Op::LOCAL_ORDER_BRANCH) {
                // Warm, preallocated stack only: the original program would
                // use two temporary cells, then return to the exact same
                // stack shape. Fallback preserves original growth/allocation
                // charges and trap order for tight limits. Controlled runs
                // preserve their per-op cancellation/deadline polling.
                if(!controlled && steps>=3 && lim.stack_items-live_stack>=2 &&
                        stack.capacity()-stack.size()>=2) {
                    const auto lhs=ins.operand.index;
                    const auto& rhs=code[pc];
                    const auto& operation=code[pc+1];
                    const auto& tail=code[pc+2];
                    const auto right_is_literal=rhs.op==Op::PUSHI;
                    const auto right_index=right_is_literal?0:rhs.operand.index;
                    if(lhs<fn.locals && local[lhs] && local[lhs]->tag()==Tag::Int &&
                        (right_is_literal || (right_index<fn.locals && local[right_index] &&
                                             local[right_index]->tag()==Tag::Int))) {
                        const auto a=local[lhs]->integer();
                        const auto b=right_is_literal?rhs.operand.integer:local[right_index]->integer();
                        if(op==Op::LOCAL_ARITH_STORE) {
                            const auto dest=tail.operand.index;
                            if(dest<fn.locals) {
                                tick(2);
                                // Retain exactly the checked integer operation:
                                // no unchecked arithmetic or reassociation.
                                const auto result=operation.op==Op::ADD?add(a,b):
                                    operation.op==Op::SUB?sub(a,b):mul(a,b);
                                tick();
                                local[dest]=Value::Int(result);
                                pc+=3;
                                continue;
                            }
                        } else if(tail.operand.index<code.size()) {
                            tick(3);
                            const auto cond=operation.op==Op::LT?a<b:operation.op==Op::LE?a<=b:
                                            operation.op==Op::GT?a>b:a>=b;
                            pc=cond==(tail.op==Op::JT)?tail.operand.index:pc+3;
                            continue;
                        }
                    }
                }
                op=Op::LOAD;
            }
            auto target=[&]() {auto j=ins.operand.index;need(j<code.size(),"jump target outside function");return j;};
            if(op==Op::PUSHI)push(Value::Int(ins.operand.integer));
            else if(op==Op::PUSHF)push(Value::Float(ins.operand.number));
            else if(op==Op::PUSHB)push(Value::Bool(ins.operand.integer!=0));
            else if(op==Op::PUSHS)push(decode(*ins.text));
            else if(op==Op::PUSHU)push({});
            else if(op==Op::LOAD) {
                auto i=ins.operand.index;need(i<fn.locals && local[i].has_value(),"uninitialized or invalid local");push(*local[i]);
            } else if(op==Op::STORE) {
                auto i=ins.operand.index;need(i<fn.locals,"invalid local");local[i]=pop();
            } else if(op==Op::LIST) {
                auto count=ins.operand.index;need(count<=stack.size() && count<=lim.list_items,"invalid or oversized collection");
                charge_array<Value>(count);
                std::vector<Value> values(count);
                for(std::size_t i=count;i>0;--i)values[i-1]=pop();
                push(list_value(std::move(values)));
            } else if(op==Op::LISTFLAT) {
                auto count=ins.operand.index;
                need(count>=1 && count<=4096 && count<=stack.size(),"invalid flat-list chunk count");
                const std::size_t begin=stack.size()-count;
                std::size_t size=0;
                for(std::size_t i=begin;i<stack.size();++i){
                    need(stack[i].tag()==Tag::List,"flat-list merge requires lists");
                    const auto n=stack[i].list().size();
                    need(n<=lim.list_items-size,"collection length limit exceeded");
                    size+=n;
                }
                tick(count+size);
                charge_array<Value>(size);
                std::vector<Value> values; values.reserve(size);
                for(std::size_t i=begin;i<stack.size();++i) {
                    const auto& chunk=stack[i].list();
                    values.insert(values.end(),chunk.begin(),chunk.end());
                }
                stack.resize(begin);
                live_stack-=count;
                push(list_value(std::move(values)));
            } else if(op==Op::INDEX) {
                auto i=integer(pop());auto v=pop();need(v.tag()==Tag::List,"index requires list");
                need(i>=0 && static_cast<std::uint64_t>(i)<v.list().size(),"list index out of bounds");
                push((v.list())[static_cast<std::size_t>(i)]);
            } else if(op==Op::LEN)push(Value::Int(static_cast<std::int64_t>(length(pop()))));
            else if(op==Op::NEG) {
                auto v=pop();if(v.tag()==Tag::Int){need(v.integer()!=Imin,"integer overflow");push(Value::Int(-v.integer()));}
                else {need(v.tag()==Tag::Float,"negation requires numeric value");push(Value::Float(-v.number()));}
            } else if(op==Op::NOT)push(Value::Bool(!boolean(pop())));
            else if(op==Op::ADD||op==Op::SUB||op==Op::MUL||op==Op::DIV||op==Op::MOD){auto b=pop();auto a=pop();push(arithmetic(op,a,b));}
            else if(op==Op::EQ||op==Op::NE) {
                auto b=pop();auto a=pop();
                need(printable(a) && printable(b),"cannot compare opaque value");
                auto eq=equal(a,b);push(Value::Bool(op==Op::EQ?eq:!eq));
            } else if(op==Op::LT||op==Op::LE||op==Op::GT||op==Op::GE) {
                auto b=pop();auto a=pop();auto c=ordered(a,b);
                push(Value::Bool(op==Op::LT?c<0:op==Op::LE?c<=0:op==Op::GT?c>0:c>=0));
            } else if(op==Op::JMP)pc=target();
            else if(op==Op::JF || op==Op::JT) {auto cond=boolean(pop());if(cond==(op==Op::JT))pc=target();}
            else if(op==Op::ASYNCMAP) {
                need(!pending_async,"nested async scope");
                auto values=pop();push(async_map(*ins.text,values));
            }else if(op==Op::ASYNCBEGIN) {
                need(!pending_async && handlers.empty() && stack.size()==1,"invalid async scope entry");
                auto values=pop();pending_async=start_async(*ins.text,values,true);
            }else if(op==Op::ASYNCEND) {
                need(pending_async && stack.empty(),"invalid async scope join");
                push(finish_async(std::move(pending_async)));
            }
            else if(op==Op::CALL) {
                auto count=ins.operand.index;need(count<=stack.size(),"call argument stack underflow");
                // Borrow the contiguous tail of this frame until the
                // synchronous call returns. The caller can neither push nor
                // reallocate its stack while suspended; callee locals own
                // moved argument values. Native calls may borrow immutable
                // payloads until their result is constructed.
                // Keep the old argument allocation charge and live-stack
                // decrement, so configured limits and fuel are unchanged.
                charge_array<Value>(count);
                const auto begin=stack.size()-count;
                Value* actual=count?stack.data()+begin:nullptr;
                checkpoint();
                live_stack-=count;
                Value result;
                try {result=call(*ins.text,actual,count);}
                catch(...){stack.resize(begin);throw;}
                stack.resize(begin);
                push(std::move(result));
                checkpoint();
            } else if(op==Op::TRY) {
                need(stack.empty()&&handlers.size()<32,"invalid exception handler stack");
                if(handlers.size()==handlers.capacity()){
                    const auto n=std::min<std::size_t>(32,std::max<std::size_t>(1,handlers.capacity()*2));
                    charge_array<std::size_t>(n);handlers.reserve(n);
                }
                handlers.push_back(target());
            } else if(op==Op::ENDTRY) {
                need(stack.empty()&&!handlers.empty(),"invalid ENDTRY");handlers.pop_back();
            } else if(op==Op::THROW) {
                throw GuestThrow{integer(pop())};
            } else if(op==Op::RET) {
                need(!pending_async,"cannot return before async scope joins");
                need(stack.size()==1,"invalid return stack shape");
                auto value=pop();need(conforms(value,fn.result),"function result type mismatch");
                return value;
            } else if(op==Op::PRINT) {print(pop());push({});}
            else if(op==Op::UNTRUST) {
                auto v=pop();need(v.tag()==Tag::String,"untrusted requires string");
                push(v.untrusted());
            } else if(op==Op::POP)pop();
            else if(op==Op::DUP){need(!stack.empty(),"operand stack underflow");push(stack.back());}
            else throw Error("unknown instruction");
            } catch(const GuestThrow& guest) {
                if(handlers.empty())throw;
                pc=handlers.back();handlers.pop_back();
                live_stack-=stack.size();stack.clear();
                checkpoint();
                push(Value::Int(guest.code));
            }
        }
        throw Error("function ended without RET");
    }
public:
    Machine(const Program& p,const PreparedCode& code,std::size_t code_charge,
            std::ostream& out,const Limits& limits)
        :program(p),prepared(code),output(out),lim(limits),steps(lim.steps),budget(lim.allocation_bytes),out_budget(lim.output_bytes) {
        need(lim.steps && lim.frame_depth && lim.stack_items && lim.list_items && lim.string_bytes && lim.allocation_bytes && lim.output_bytes,"limits must be positive");
        need(lim.stack_items<=1'000'000 && lim.list_items<=1'000'000 && lim.string_bytes<=16'000'000,"invalid runtime limits");
        need(lim.timeout_ms<=30000,"invalid execution timeout");
        controlled=lim.timeout_ms || lim.cancel;
        if(lim.timeout_ms) deadline=Clock::now()+std::chrono::milliseconds(lim.timeout_ms);
        checkpoint();
        // Retain prior logical metadata charge in O(1), no copy per invocation.
        charge(code_charge);
    }
    void run(){call("main",nullptr,0);checkpoint();}
    HostValue run_host(const std::string& name,const std::vector<HostValue>& input){
        need(name.rfind("__v8_",0)!=0,"internal guest function cannot be host entrypoint");
        auto f=program.functions.find(name);
        need(f!=program.functions.end(),"unknown host invocation target");
        const auto& fn=f->second;
        auto scalar=[](std::string_view t){return t=="Unit"||t=="Int"||t=="Float"||t=="Bool"||t=="String";};
        need(scalar(fn.result),"host invocation requires scalar result");
        need(input.size()==fn.argc && input.size()==fn.params.size(),"host argument count mismatch");
        for(const auto& t:fn.params)need(scalar(t),"host invocation requires scalar parameters");
        charge_array<Value>(input.size());
        std::vector<Value> actual;actual.reserve(input.size());
        for(const auto& v:input){
            switch(v.kind){
                case HostValue::Kind::Unit:actual.emplace_back();break;
                case HostValue::Kind::Int:actual.push_back(Value::Int(v.integer));break;
                case HostValue::Kind::Float:actual.push_back(Value::Float(v.number));break;
                case HostValue::Kind::Bool:actual.push_back(Value::Bool(v.boolean));break;
                case HostValue::Kind::String:
                    need(v.text.size()<=lim.string_bytes,"string byte limit exceeded");
                    tick(v.text.size()/64);charge(v.text.size()+1);
                    utf8_len(v.text);
                    actual.push_back(string_value(v.text));break;
                default:throw Error("unknown host argument kind");
            }
        }
        const auto result=call(name,actual.data(),actual.size());
        checkpoint();
        HostValue out;
        switch(result.tag()){
            case Tag::Unit:break;
            case Tag::Int:out.kind=HostValue::Kind::Int;out.integer=result.integer();break;
            case Tag::Float:out.kind=HostValue::Kind::Float;out.number=result.number();break;
            case Tag::Bool:out.kind=HostValue::Kind::Bool;out.boolean=result.boolean();break;
            case Tag::String:
                out.kind=HostValue::Kind::String;
                charge(result.text().size()+1);
                need(result.text().size()<=out_budget,"output budget exceeded");
                out.text=result.text();break;
            default:throw Error("host invocation requires scalar result");
        }
        checkpoint();
        return out;
    }
};
} // namespace


// Stable owned source and predecoded operands; published read-only.
struct PreparedProgram::Impl {
    const Program program;
    PreparedCode prepared;
    std::size_t code_charge=0;
    explicit Impl(Program p):program(std::move(p)) {
        std::size_t compiled_count=0;
        for(const auto& pair:program.functions) {
            const auto& code=pair.second.code;
            need(code.size()<=100'000-compiled_count,"instruction limit exceeded");
            compiled_count+=code.size();
            code_charge+=code.size()*sizeof(Decoded)+sizeof(std::vector<Decoded>)+pair.first.size()+128;
            auto& dst=prepared[pair.first];dst.reserve(code.size());
            for(const auto& ins:code)dst.push_back(decode_instruction(ins));
            specialize_locals(dst);
        }
    }
};
PreparedProgram::PreparedProgram(Program p):impl_(std::make_shared<const Impl>(std::move(p))) {}
PreparedProgram prepare(Program program) {
    verify(program);
    return PreparedProgram(std::move(program));
}
PreparedProgram load_prepared(std::istream& input) {
    // load() already verifies, including unreachable instruction shape.
    return PreparedProgram(load(input));
}
const Function* PreparedProgram::function(const std::string& name) const {
    if(!impl_) return nullptr;
    auto found=impl_->program.functions.find(name);
    return found==impl_->program.functions.end()?nullptr:&found->second;
}
std::size_t value_cell_bytes() noexcept {return sizeof(Value);}

void execute(const PreparedProgram& program,std::ostream& output,const Limits& limits) {
    try {
        need(static_cast<bool>(program.impl_),"invalid prepared program");
        const auto& p=*program.impl_;
        Machine(p.program,p.prepared,p.code_charge,output,limits).run();
    }
    catch(const GuestThrow&) {throw Error("uncaught guest exception");}
    catch(const vd::Error& e) {throw Error(e.what());}
    catch(const vr::Error& e) {throw Error(e.what());}
    catch(const std::bad_alloc&) { throw Error("runtime allocation failed"); }
    catch(const std::length_error&) { throw Error("runtime size limit exceeded"); }
}
void execute(const Program& program,std::ostream& output,const Limits& limits) {
    try {execute(prepare(program),output,limits);}
    catch(const std::bad_alloc&) {throw Error("runtime allocation failed");}
    catch(const std::length_error&) {throw Error("runtime size limit exceeded");}
}
HostValue invoke(const PreparedProgram& program,const std::string& function,
                 const std::vector<HostValue>& args,std::ostream& output,
                 const Limits& limits) {
    try {
        need(static_cast<bool>(program.impl_),"invalid prepared program");
        const auto& p=*program.impl_;
        return Machine(p.program,p.prepared,p.code_charge,output,limits).run_host(function,args);
    }
    catch(const GuestThrow&) {throw Error("uncaught guest exception");}
    catch(const vd::Error& e) {throw Error(e.what());}
    catch(const vr::Error& e) {throw Error(e.what());}
    catch(const std::bad_alloc&) {throw Error("runtime allocation failed");}
    catch(const std::length_error&) {throw Error("runtime size limit exceeded");}
}
HostValue invoke(const Program& program,const std::string& function,
                 const std::vector<HostValue>& args,std::ostream& output,
                 const Limits& limits) {
    try {return invoke(prepare(program),function,args,output,limits);}
    catch(const std::bad_alloc&) {throw Error("runtime allocation failed");}
    catch(const std::length_error&) {throw Error("runtime size limit exceeded");}
}
} // namespace vvm
