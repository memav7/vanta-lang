#pragma once
// Experimental internal register IR: independently verify VBC, then map
// every reachable instruction to fixed local and operand register slots.
// No guest-supplied register IR, I/O, collections or native calls.
#include "vvm.hpp"
#include "numeric.hpp"
#include "float_text.hpp"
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

enum class Kind : std::uint8_t {Unset,Int,Bool,Unit,Float};
inline Kind kind(std::string_view name){
    if(name=="Int") return Kind::Int;
    if(name=="Float") return Kind::Float;
    if(name=="Bool") return Kind::Bool;
    if(name=="Unit") return Kind::Unit;
    throw Error("register VM unsupported signature type");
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
    Invalid,PushInt,PushFloat,PushBool,PushUnit,Load,Store,Neg,Not,
    Add,Sub,Mul,Div,Mod,Eq,Ne,Lt,Le,Gt,Ge,Jmp,Jf,Jt,Call,Ret,Pop,Dup,Try,EndTry,Throw
};
inline Op decode(std::string_view op){
    if(op=="PUSHI")return Op::PushInt;
    if(op=="PUSHF")return Op::PushFloat;
    if(op=="PUSHB")return Op::PushBool;
    if(op=="PUSHU")return Op::PushUnit;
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
    Kind result=Kind::Unset;
    std::size_t locals=0, max_height=0;
    std::vector<Kind> params;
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
            (void)detail::kind(fn.result);
            for(const auto& t:fn.params)(void)detail::kind(t);
            for(const auto& ins:fn.code){
                auto op=detail::decode(ins.op);
                if(op==Op::Call){
                    detail::need(program.functions.count(ins.args[0])!=0,"register VM rejects native calls");
                    include(ins.args[0]);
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
                    case Op::Load:push=1;break;
                    case Op::Store:case Op::Pop:case Op::Ret:case Op::Throw:pop=1;break;
                    case Op::Try:ir.target=detail::parse<std::uint32_t>(src.args[0]);break;
                    case Op::EndTry:break;
                    case Op::Neg:case Op::Not:pop=1;push=1;break;
                    default:
                        if(detail::binary(ir.op)){pop=2;push=1;}
                        else if(ir.op==Op::Call){pop=detail::parse<std::size_t>(src.args[1]);push=1;
                            ir.argc=detail::slot(pop);ir.target=static_cast<std::uint32_t>(ids.at(src.args[0]));}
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
                if(detail::binary(ir.op))ir.rhs=detail::slot(fn.locals+base+1);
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
            out.metadata_+=dst.code.capacity()*sizeof(Ir)+dst.params.capacity()*sizeof(Kind);
        }
        return out;
    }
    struct GuestThrow { std::int64_t code; };
    class Machine {
        const Prepared& p_;
        Limits limits_;
        std::uint64_t steps_;
        std::size_t allocation_,live_=0,frames_=0;
        using Clock=std::chrono::steady_clock;
        Clock::time_point deadline_=Clock::time_point::max();
        unsigned poll_=0;
        bool controlled_;
        void checkpoint(){
            if(controlled_&&((limits_.cancel&&limits_.cancel->load(std::memory_order_relaxed))||
                (limits_.timeout_ms&&Clock::now()>=deadline_)))throw Cancelled("execution cancelled or deadline exceeded");
        }
        void tick(){
            detail::need(steps_>0,"execution step budget exceeded");--steps_;
            if(controlled_&&((++poll_&255u)==0))checkpoint();
        }
        void charge(std::size_t bytes){
            detail::need(bytes<=allocation_,"allocation budget exceeded");allocation_-=bytes;
        }
        void change_live(std::size_t before,std::size_t after){
            detail::need(before<=live_,"invalid register VM live operands");
            detail::need(after<=limits_.stack_items-(live_-before),"operand stack limit exceeded");
            live_=live_-before+after;
        }
        Cell call(std::size_t id,const Cell* args,std::size_t argc){
            tick();const auto& fn=p_.functions_.at(id);
            detail::need(argc==fn.params.size(),"function argument count mismatch");
            for(std::size_t i=0;i<argc;++i){tick();detail::need(args[i].type==fn.params[i],"function argument type mismatch");}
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
                        regs[ir.dst]=detail::arithmetic(ir.op,regs[ir.lhs],regs[ir.rhs]);
                        break;
                    case Op::Eq:case Op::Ne:{
                        set_live(ir.after);
                        // Stack VM charges both scalar printable checks and
                        // scalar equality separately from the EQ/NE opcode.
                        tick();tick();tick();
                        const auto& a=regs[ir.lhs];const auto& b=regs[ir.rhs];
                        bool equal;
                        if(a.numeric()&&b.numeric())equal=detail::compare_numeric(a,b)==0;
                        else {
                            detail::need(a.type!=Kind::Unset&&a.type==b.type,"equality type mismatch");
                            equal=a.data==b.data;
                        }
                        regs[ir.dst]=Cell::boolean(ir.op==Op::Eq?equal:!equal);break;
                    }
                    case Op::Lt:case Op::Le:case Op::Gt:case Op::Ge:{
                        set_live(ir.after);
                        auto a=regs[ir.lhs],b=regs[ir.rhs];
                        detail::need(a.numeric()&&b.numeric(),"expected comparable values");
                        auto c=detail::compare_numeric(a,b);
                        regs[ir.dst]=Cell::boolean(ir.op==Op::Lt?c<0:ir.op==Op::Le?c<=0:ir.op==Op::Gt?c>0:c>=0);break;
                    }
                    case Op::Jmp:pc=ir.target;break;
                    case Op::Jf:case Op::Jt:{
                        set_live(ir.after);
                        if(regs[ir.lhs].as_bool()==(ir.op==Op::Jt))pc=ir.target;
                        break;
                    }
                    case Op::Call:{
                        checkpoint();
                        set_live(ir.before-ir.argc);
                        // The caller register file is fixed and suspended:
                        // contiguous operand slots stay valid through calls.
                        const auto result=call(ir.target,ir.argc?regs.data()+ir.lhs:nullptr,ir.argc);
                        set_live(ir.after);regs[ir.dst]=result;
                        checkpoint();break;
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
                        set_live(0);const auto result=regs[ir.lhs];tick();
                        detail::need(result.type==fn.result,"function result type mismatch");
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
        Machine(const Prepared& p,const Limits& limits):p_(p),limits_(limits),steps_(limits.steps),
            allocation_(limits.allocation_bytes),controlled_(limits.timeout_ms||limits.cancel){
            detail::need(limits.steps&&limits.frame_depth&&limits.stack_items&&limits.list_items&&
                limits.string_bytes&&limits.allocation_bytes&&limits.output_bytes,"limits must be positive");
            detail::need(limits.stack_items<=1'000'000&&limits.list_items<=1'000'000&&
                limits.string_bytes<=16'000'000,"invalid runtime limits");
            detail::need(limits.timeout_ms<=30000,"invalid execution timeout");
            if(limits.timeout_ms)deadline_=Clock::now()+std::chrono::milliseconds(limits.timeout_ms);
            checkpoint();charge(p.metadata_);
        }
        HostValue run(const std::vector<HostValue>& input){
            detail::need(input.size()==p_.functions_[0].params.size(),"host argument count mismatch");
            charge(input.size()*sizeof(Cell));
            std::vector<Cell> args;args.reserve(input.size());
            for(const auto& v:input)args.push_back(detail::from_host(v));
            auto result=call(0,args.data(),args.size());
            checkpoint();return detail::to_host(result);
        }
    };
    Prepared()=default;
public:
    static Prepared prepare(const Program& p,const std::string& entry){
        try{vvm::verify(p);return lower(p,entry);}
        catch(const std::bad_alloc&){throw Error("runtime allocation failed");}
        catch(const std::length_error&){throw Error("runtime size limit exceeded");}
    }
    HostValue invoke(const std::vector<HostValue>& args,const Limits& limits={})const{
        detail::need(!functions_.empty(),"invalid prepared register VM program");
        try{return Machine(*this,limits).run(args);}
        catch(const GuestThrow&){throw Error("uncaught guest exception");}
        catch(const std::bad_alloc&){throw Error("runtime allocation failed");}
        catch(const std::length_error&){throw Error("runtime size limit exceeded");}
    }
    std::size_t instruction_count()const noexcept{return instructions_;}
    std::size_t function_count()const noexcept{return functions_.size();}
};
} // namespace vvm::register_vm
