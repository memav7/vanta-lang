#include <set>
#include "vvm.hpp"
#include "float_text.hpp"

#include <algorithm>
#include <array>
#include <bitset>
#include <memory>
#include <charconv>
#include <cmath>
#include <deque>
#include <limits>
#include <sstream>
#include <string_view>
#include <system_error>
#include <unordered_map>

namespace vvm {
namespace {
constexpr std::size_t MAX_BYTECODE_INPUT = 4 * 1024 * 1024;
constexpr std::size_t MAX_LINE = 2'000'032;
constexpr std::size_t MAX_LINES = 105'000;
constexpr std::size_t MAX_FUNCTIONS = 512;
constexpr std::size_t MAX_INSTRUCTIONS = 100'000;
constexpr std::size_t MAX_LOCALS = 4096;
constexpr std::size_t MAX_PARAMS = 256;
constexpr std::size_t MAX_LIST = 100'000;
constexpr std::size_t MAX_STRING = 1'000'000;
constexpr std::size_t MAX_STACK = 4096;

[[noreturn]] void bad(const std::string& reason) {
    throw Error("invalid bytecode: " + reason);
}

bool identifier(std::string_view s) {
    if (s.empty() || s.size() > 128) return false;
    auto alpha = [](char c) { return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c == '_'; };
    if (!alpha(s.front())) return false;
    return std::all_of(s.begin(), s.end(), [&](char c) {
        return alpha(c) || (c >= '0' && c <= '9');
    });
}

std::size_t num(const std::string& s) {
    if (s.empty() || s.size() > 20) bad("invalid unsigned operand");
    std::size_t n = 0;
    auto converted = std::from_chars(s.data(), s.data()+s.size(), n);
    if (converted.ec != std::errc{} || converted.ptr != s.data()+s.size())
        bad("invalid unsigned operand");
    return n;
}

void check_int(const std::string& s) {
    if (s.empty() || s.size() > 20) bad("invalid Int literal");
    std::int64_t x = 0;
    auto converted = std::from_chars(s.data(), s.data()+s.size(), x);
    if (converted.ec != std::errc{} || converted.ptr != s.data()+s.size())
        bad("invalid Int literal");
}

void check_float(const std::string& s) {
    if (s.empty() || s.size() > 64) bad("invalid Float literal");
    double x = 0;
    if (!float_parse(s,x))
        bad("invalid Float literal");
}

bool valid_type(std::string_view t, unsigned depth = 0) {
    if (depth > 16) return false;
    if (t == "Int" || t == "Float" || t == "Bool" || t == "String" ||
        t == "Unit" || t == "UntrustedString" || t == "Bytes" ||
        t == "PackedInts" || t == "PagedPacked" || t == "SortedInts" || t == "RecordValue") return true;
    if (t.size() >= 7 && t.substr(0, 5) == "List[" && t.back() == ']')
        return valid_type(t.substr(5, t.size()-6), depth+1);
    return false;
}

int hex(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    return -1;
}

// Validate hex and strict RFC 3629 UTF-8 in one pass without decoding into
// a second allocation. Unpaired surrogates and overlong sequences are rejected.
void check_string(const std::string& s) {
    if (s == "-") return;
    if (s.empty() || s.size() % 2 || s.size()/2 > MAX_STRING)
        bad("invalid String encoding or length");
    std::uint32_t cp = 0, lowest = 0;
    unsigned remaining = 0;
    for (std::size_t i = 0; i < s.size(); i += 2) {
        int a = hex(s[i]), b = hex(s[i+1]);
        if (a < 0 || b < 0) bad("invalid String hexadecimal operand");
        auto byte = static_cast<unsigned>((a << 4) | b);
        if (remaining == 0) {
            if (byte <= 0x7F) continue;
            if (byte >= 0xC2 && byte <= 0xDF) {
                cp = byte & 0x1F; remaining = 1; lowest = 0x80;
            } else if (byte >= 0xE0 && byte <= 0xEF) {
                cp = byte & 0x0F; remaining = 2; lowest = 0x800;
            } else if (byte >= 0xF0 && byte <= 0xF4) {
                cp = byte & 0x07; remaining = 3; lowest = 0x10000;
            } else bad("invalid String UTF-8 lead byte");
        } else {
            if ((byte & 0xC0) != 0x80) bad("invalid String UTF-8 continuation");
            cp = (cp << 6) | (byte & 0x3F);
            if (--remaining == 0 &&
                (cp < lowest || cp > 0x10FFFF || (cp >= 0xD800 && cp <= 0xDFFF)))
                bad("invalid String Unicode scalar");
        }
    }
    if (remaining != 0) bad("truncated String UTF-8");
}

bool native_name(std::string_view s) {
    // VBC2 legacy user-defined names take precedence over later compact natives.
    return s == "sortInts" || s == "binarySearch" || s == "topInts" || s == "parallelSquares";
}

bool reserved(std::string_view s) {
    return native_name(s) || s == "print" || s == "len" || s == "untrusted";
}

std::vector<std::string> tokenize(std::string line) {
    // Accept LF and CRLF physical lines only; bytecode text is ASCII.
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line.size() > MAX_LINE) bad("line length limit exceeded");
    for (unsigned char c : line)
        if ((c < 32 && c != '\t') || c > 126) bad("illegal byte in bytecode text");
    std::vector<std::string> words;
    // A host application may set a custom global locale. VBC's delimiters
    // are ASCII space and tab, not the host locale's whitespace classes.
    std::size_t pos=0;
    while (pos<line.size()) {
        while(pos<line.size()&&(line[pos]==' '||line[pos]=='\t'))++pos;
        if(pos==line.size())break;
        const auto start=pos;
        while(pos<line.size()&&line[pos]!=' '&&line[pos]!='\t')++pos;
        if (words.size() >= MAX_PARAMS + 5) bad("too many fields on line");
        words.emplace_back(line.substr(start,pos-start));
    }
    return words;
}

struct StackEffect { std::size_t pop, push; };
StackEffect inspect(const Program& program, const Function& fn, const Instr& ins) {
    const auto& op = ins.op;
    const auto& args = ins.args;
    auto exact = [&](std::size_t n) {
        if (args.size() != n) bad("incorrect instruction operand count");
    };
    if (op == "PUSHI") { exact(1); check_int(args[0]); return {0,1}; }
    if (op == "PUSHF") { exact(1); check_float(args[0]); return {0,1}; }
    if (op == "PUSHB") {
        exact(1);
        if (args[0] != "0" && args[0] != "1") bad("invalid Bool literal");
        return {0,1};
    }
    if (op == "PUSHS") { exact(1); check_string(args[0]); return {0,1}; }
    if (op == "PUSHU") { exact(0); return {0,1}; }
    if (op == "LOAD" || op == "STORE") {
        exact(1);
        if (num(args[0]) >= fn.locals) bad("local slot out of range");
        return op == "LOAD" ? StackEffect{0,1} : StackEffect{1,0};
    }
    if (op == "LIST") {
        exact(1);
        std::size_t count = num(args[0]);
        if (count > MAX_LIST) bad("list item limit exceeded");
        return {count,1};
    }
    if (op == "LISTFLAT") {
        exact(1);
        auto count=num(args[0]);
        if(count==0 || count>MAX_STACK) bad("invalid list chunk count");
        return {count,1};
    }
    if (op == "INDEX" || op == "ADD" || op == "SUB" || op == "MUL" ||
        op == "DIV" || op == "MOD" || op == "EQ" || op == "NE" ||
        op == "LT" || op == "LE" || op == "GT" || op == "GE") {
        exact(0); return {2,1};
    }
    if (op == "LEN" || op == "NEG" || op == "NOT" || op == "PRINT" ||
        op == "UNTRUST") { exact(0); return {1,1}; }
    if (op == "JMP" || op == "JF" || op == "JT") {
        exact(1);
        if (num(args[0]) >= fn.code.size()) bad("jump target out of range");
        return {op == "JMP" ? 0u : 1u, 0};
    }
    if (op == "ASYNCMAP" || op == "ASYNCBEGIN") {
        exact(1);
        auto target=program.functions.find(args[0]);
        if(target==program.functions.end() || target->second.params!=std::vector<std::string>{"Int"} ||
           target->second.result!="Int") bad("async target requires guest Int -> Int");
        return {1,op=="ASYNCMAP"?1u:0u};
    }
    if (op == "ASYNCEND") { exact(0); return {0,1}; }
    if (op == "CALL") {
        exact(2);
        if (!identifier(args[0])) bad("invalid callee name");
        std::size_t count = num(args[1]);
        if (count != arity(program, args[0])) bad("call arity mismatch");
        return {count,1};
    }
    if (op == "TRY") {
        exact(1);
        if (num(args[0]) >= fn.code.size()) bad("exception handler target out of range");
        return {0,0};
    }
    if (op == "ENDTRY") { exact(0); return {0,0}; }
    if (op == "RET" || op == "POP" || op == "THROW") { exact(0); return {1,0}; }
    if (op == "DUP") { exact(0); return {1,2}; }
    bad("unknown instruction");
}

// Abstract values keep possible primitive/list shapes instead of trusting
// bytecode local declarations (there are none). Empty list shapes are
// polymorphic: a list at depth d with no elements conforms to any list
// type at depth >= d. No successful INDEX on an empty list is possible.
enum Base : unsigned { Empty, Int, Float, Bool, String, Unit, Untrusted,
                       Bytes, Packed, Paged, Sorted, Record, BaseCount };
constexpr unsigned MaxTypeDepth=16;
using Type=std::bitset<BaseCount*(MaxTypeDepth+1)>;
constexpr unsigned shape(unsigned depth,Base base){return depth*BaseCount+base;}
Type one(unsigned depth,Base base){return Type{}.set(shape(depth,base));}
constexpr std::array<std::string_view,BaseCount> type_names={
    "?", "Int","Float","Bool","String","Unit","UntrustedString",
    "Bytes","PackedInts","PagedPacked","SortedInts","RecordValue"};
Type from_name(std::string_view t){
    unsigned depth=0;
    while(t.size()>=7 && t.substr(0,5)=="List[" && t.back()==']'){
        t=t.substr(5,t.size()-6);++depth;
    }
    for(unsigned i=1;i<BaseCount;++i)if(t==type_names[i] && depth<=MaxTypeDepth)
        return one(depth,static_cast<Base>(i));
    bad("unknown abstract type");
}
template<class F> bool each(const Type&t,F f){
    for(unsigned i=0;i<t.size();++i) if(t.test(i))
        if(!f(i/BaseCount,static_cast<Base>(i%BaseCount)))return false;
    return true;
}
bool scalar_only(const Type&t,Base b){return (t & ~one(0,b)).none();}
bool numeric(const Type&t){return (t & ~(one(0,Int)|one(0,Float))).none();}
bool list_only(const Type&t){return each(t,[](unsigned d,Base){return d>0;});}
bool displayable(const Type&t){return each(t,[](unsigned,Base b){return b<=Unit;});}
bool assignable(const Type& actual,const Type& expected){
    unsigned ed=0;Base eb=Empty;
    each(expected,[&](unsigned d,Base b){ed=d;eb=b;return true;});
    return each(actual,[&](unsigned d,Base b){return (d==ed&&b==eb) || (b==Empty&&d>0&&d<=ed);});
}
Type wrapped(const Type& t){
    if(t.none())return one(1,Empty);
    if((t>>(BaseCount*MaxTypeDepth)).any())bad("abstract collection nesting limit exceeded");
    return t<<BaseCount;
}
Type inner(const Type&t){
    if(!list_only(t))bad("index/flatten requires list");
    auto out=t>>BaseCount;
    out.reset(shape(0,Empty));
    return out;
}
bool shape_eq(unsigned ad,Base a,unsigned bd,Base b){
    if(a==Empty && ad>0 && ad<=bd)return true;
    if(b==Empty && bd>0 && bd<=ad)return true;
    return ad==bd && (a==b || ((a==Int||a==Float)&&(b==Int||b==Float)));
}
struct State {
    std::vector<Type> stack;
    std::vector<Type> locals;
    std::vector<unsigned char> initialized;
    std::vector<std::size_t> handlers;
    bool async_active=false;
};
constexpr std::size_t MaxAnalysisCells=2'000'000; // ~64 MiB of type cells
constexpr std::size_t MaxAnalysisWork=20'000'000;
void check_function(const Program& prog, const Function& fn, std::size_t& budget) {
    if (fn.code.empty() || fn.code.size() > MAX_INSTRUCTIONS) bad("invalid function code size");
    // Inspect every instruction, including unreachable instructions, first.
    std::vector<StackEffect> effects;effects.reserve(fn.code.size());
    std::vector<unsigned char> leader(fn.code.size(),0);leader[0]=1;
    for(std::size_t pc=0;pc<fn.code.size();++pc){
        const auto& ins=fn.code[pc];effects.push_back(inspect(prog,fn,ins));
        if(ins.op=="TRY"){
            auto handler=num(ins.args[0]);
            if(handler<=pc)bad("exception handler must be forward");
            leader[handler]=1;
        }
        if(ins.op=="JMP"||ins.op=="JF"||ins.op=="JT"){
            leader[num(ins.args[0])]=1;
            if(ins.op!="JMP"&&pc+1<fn.code.size())leader[pc+1]=1;
        }
    }
    // States only at CFG block entrances; straight-line code needs one
    // state rather than duplicating stack and locals at every instruction.
    std::vector<std::unique_ptr<State>> states(fn.code.size());
    std::vector<unsigned char> queued(fn.code.size(),0);
    std::deque<std::size_t> work;
    std::size_t stored=0;
    auto charge=[&](std::size_t n){if(n>budget)bad("type analysis work limit exceeded");budget-=n;};
    auto enqueue=[&](std::size_t pc,const State& incoming){
        if(pc>=fn.code.size())bad("reachable function fallthrough");
        auto cells=incoming.locals.size()+incoming.stack.size()+incoming.handlers.size();
        charge(cells+1);
        bool changed=false;
        if(!states[pc]){
            if(cells>MaxAnalysisCells-stored)bad("type analysis state limit exceeded");
            stored+=cells;states[pc]=std::make_unique<State>(incoming);changed=true;
        }else{
            auto& old=*states[pc];
            if(old.handlers!=incoming.handlers)bad("inconsistent exception handlers at control-flow join");
            if(old.async_active!=incoming.async_active)bad("inconsistent async scope at control-flow join");
            if(old.stack.size()!=incoming.stack.size())bad("inconsistent stack height at control-flow join");
            for(std::size_t i=0;i<old.stack.size();++i){
                auto t=old.stack[i]|incoming.stack[i];if(t!=old.stack[i]){changed=true;old.stack[i]=t;}
            }
            for(std::size_t i=0;i<old.locals.size();++i){
                if(old.initialized[i]&&!incoming.initialized[i]){old.initialized[i]=0;old.locals[i].reset();changed=true;}
                else if(old.initialized[i]){
                    auto t=old.locals[i]|incoming.locals[i];if(t!=old.locals[i]){changed=true;old.locals[i]=t;}
                }
            }
        }
        if(changed&&!queued[pc]){queued[pc]=1;work.push_back(pc);}
    };
    State initial;
    initial.locals.resize(fn.locals);initial.initialized.resize(fn.locals,0);
    for(std::size_t i=0;i<fn.argc;++i){
        initial.locals[i]=from_name(fn.params[i]);initial.initialized[i]=1;
    }
    enqueue(0,initial);
    while(!work.empty()){
        auto pc=work.front();work.pop_front();queued[pc]=0;
        State state=*states[pc];
        for(;;++pc){
            if(pc>=fn.code.size())bad("reachable function fallthrough");
            const auto& ins=fn.code[pc];const auto& op=ins.op;const auto& effect=effects[pc];
            charge(1+effect.pop+effect.push);
            auto h=state.stack.size();
            if(h<effect.pop)bad("reachable stack underflow");
            if(h-effect.pop+effect.push>MAX_STACK)bad("stack item limit exceeded");
            auto pop=[&](){auto t=state.stack.back();state.stack.pop_back();return t;};
            auto push=[&](Type t){state.stack.push_back(t);};
            auto exceptional=[&](){
                if(state.handlers.empty())return;
                State caught=state;
                auto target=caught.handlers.back();caught.handlers.pop_back();
                caught.stack.clear();caught.stack.push_back(one(0,Int));
                enqueue(target,caught);
            };
            if(op=="PUSHI")push(one(0,Int));
            else if(op=="PUSHF")push(one(0,Float));
            else if(op=="PUSHB")push(one(0,Bool));
            else if(op=="PUSHS")push(one(0,String));
            else if(op=="PUSHU")push(one(0,Unit));
            else if(op=="LOAD"){
                auto i=num(ins.args[0]);if(!state.initialized[i])bad("uninitialized local");
                push(state.locals[i]);
            }else if(op=="STORE"){
                auto i=num(ins.args[0]);state.locals[i]=pop();state.initialized[i]=1;
            }else if(op=="LIST"||op=="LISTFLAT"){
                Type result;
                for(std::size_t i=0;i<effect.pop;++i){
                    auto t=pop();
                    result|=op=="LISTFLAT"?inner(t):t;
                }
                push(wrapped(result));
            }else if(op=="INDEX"){
                if(!scalar_only(pop(),Int))bad("index requires Int");
                push(inner(pop()));
            }else if(op=="LEN"){
                auto t=pop();if(!each(t,[](unsigned d,Base b){return d>0||b==String;}))bad("len requires a list or string");
                push(one(0,Int));
            }else if(op=="NEG"){
                auto t=pop();if(!numeric(t))bad("negation requires numeric operand");push(t);
            }else if(op=="NOT"){
                if(!scalar_only(pop(),Bool))bad("not requires Bool");
                push(one(0,Bool));
            }else if(op=="ADD"||op=="SUB"||op=="MUL"||op=="DIV"||op=="MOD"){
                auto b=pop(),a=pop();
                if(op=="MOD"){
                    if(!scalar_only(a,Int)||!scalar_only(b,Int))bad("mod requires Int operands");
                    push(one(0,Int));
                }else if(op=="ADD"&&scalar_only(a,String)&&scalar_only(b,String)){
                    push(one(0,String));
                }else{
                    if(!numeric(a)||!numeric(b))bad("expected numeric operands");
                    if(op=="DIV")push(one(0,Float));
                    else{
                        Type r;if(a.test(shape(0,Int))&&b.test(shape(0,Int)))r|=one(0,Int);
                        if(a.test(shape(0,Float))||b.test(shape(0,Float)))r|=one(0,Float);
                        push(r);
                    }
                }
            }else if(op=="EQ"||op=="NE"){
                auto b=pop(),a=pop();
                if(!displayable(a)||!displayable(b))bad("cannot compare opaque value");
                charge(a.size()+a.count()*b.size()+1);
                if(!each(a,[&](unsigned ad,Base av){return each(b,[&](unsigned bd,Base bv){return shape_eq(ad,av,bd,bv);});}))
                    bad("equality type mismatch");
                push(one(0,Bool));
            }else if(op=="LT"||op=="LE"||op=="GT"||op=="GE"){
                auto b=pop(),a=pop();
                if(!(numeric(a)&&numeric(b))&&!(scalar_only(a,String)&&scalar_only(b,String)))bad("expected comparable values");
                push(one(0,Bool));
            }else if(op=="JMP"){
                enqueue(num(ins.args[0]),state);break;
            }else if(op=="JF"||op=="JT"){
                if(!scalar_only(pop(),Bool))bad("conditional jump requires Bool");
                enqueue(num(ins.args[0]),state);enqueue(pc+1,state);break;
            }else if(op=="TRY"){
                if(h!=0||state.handlers.size()>=32||state.async_active)bad("invalid exception handler stack");
                state.handlers.push_back(num(ins.args[0]));
                // Conservative entry edge: handlers may not depend on
                // initialization that occurs only in the protected region.
                exceptional();
            }else if(op=="ENDTRY"){
                if(h!=0||state.handlers.empty())bad("invalid ENDTRY");
                state.handlers.pop_back();
            }else if(op=="THROW"){
                if(!scalar_only(pop(),Int))bad("throw requires Int");
                exceptional();break;
            }else if(op=="ASYNCMAP"||op=="ASYNCBEGIN"){
                if(state.async_active)bad("nested async scope");
                if(!assignable(pop(),from_name("List[Int]")))bad("async input must be List[Int]");
                if(op=="ASYNCBEGIN"){
                    if(h!=1||!state.handlers.empty())bad("invalid async scope entry");
                    state.async_active=true;
                }else push(from_name("List[Int]"));
            }else if(op=="ASYNCEND"){
                if(h||!state.async_active)bad("invalid async scope join");
                state.async_active=false;
                push(from_name("List[Int]"));
            }else if(op=="CALL"){
                auto f=prog.functions.find(ins.args[0]);
                const auto* spec=f==prog.functions.end()?find_native(ins.args[0]):nullptr;
                for(std::size_t i=effect.pop;i>0;--i){
                    auto expected=spec?spec->params[i-1]:std::string_view(f->second.params[i-1]);
                    if(!assignable(pop(),from_name(expected)))
                        bad(spec?(expected=="List[Int]"?"native expected List[Int]":"native argument type mismatch"):"function argument type mismatch");
                }
                if(!spec)exceptional();
                push(from_name(spec?spec->result:std::string_view(f->second.result)));
            }else if(op=="RET"){
                if(h!=1||state.async_active)bad("RET must consume exactly one stack value and join async scope");
                if(!assignable(pop(),from_name(fn.result)))bad("function result type mismatch");
                break;
            }else if(op=="PRINT"){
                if(!displayable(pop()))bad("cannot print opaque value");
                push(one(0,Unit));
            }else if(op=="UNTRUST"){
                if(!scalar_only(pop(),String))bad("untrusted requires string");
                push(one(0,Untrusted));
            }else if(op=="POP")pop();
            else if(op=="DUP"){auto a=pop();push(a);push(a);}
            else bad("unknown instruction");
            if(pc+1<fn.code.size()&&leader[pc+1]){enqueue(pc+1,state);break;}
        }
    }
}

} // namespace

std::size_t arity(const Program& program, const std::string& function) {
    auto it = program.functions.find(function);
    if (it != program.functions.end()) return it->second.argc;
    if (const auto* native=find_native(function)) return native->count;
    bad("unknown call target");
}

void verify(const Program& program) {
    if (program.functions.empty() || program.functions.size() > MAX_FUNCTIONS)
        bad("invalid function count");
    auto main = program.functions.find("main");
    if (main == program.functions.end() || main->second.argc != 0)
        bad("main must exist with zero parameters");
    std::size_t instructions = 0, bytes = 0;
    auto charge = [&](std::size_t amount) {
        if (amount > MAX_BYTECODE_INPUT - bytes) bad("bytecode payload limit exceeded");
        bytes += amount;
    };
    // Validate all signatures before resolving any calls.
    for (const auto& pair : program.functions) {
        const auto& fn = pair.second;
        if (fn.name != pair.first || !identifier(fn.name) || reserved(fn.name))
            bad("invalid or reserved function name");
        if (fn.argc > MAX_PARAMS || fn.locals < fn.argc || fn.locals > MAX_LOCALS ||
            fn.params.size() != fn.argc)
            bad("invalid function arity or local slot count");
        if (!valid_type(fn.result)) bad("invalid function return type");
        charge(fn.name.size()); charge(fn.result.size());
        for (const auto& t : fn.params) {
            if (!valid_type(t)) bad("invalid parameter type");
            charge(t.size());
        }
        if (fn.code.size() > MAX_INSTRUCTIONS - instructions) bad("instruction limit exceeded");
        instructions += fn.code.size();
        for (const auto& ins : fn.code) {
            if (ins.op.size() > 16 || ins.args.size() > 2) bad("invalid instruction size");
            charge(ins.op.size());
            for (const auto& arg : ins.args) charge(arg.size());
        }
    }
    std::size_t analysis_budget=MaxAnalysisWork;
    for (const auto& pair : program.functions) check_function(program, pair.second, analysis_budget);
    // All instructions (including dead code) have passed operand validation.
    // Each reachable worker function is scanned once; no worker can cause
    // nested pool entry or invoke a host/native capability.
    std::set<std::string> pending,seen;
    for(const auto& pair:program.functions)
        for(const auto& ins:pair.second.code)
            if(ins.op=="ASYNCMAP"||ins.op=="ASYNCBEGIN")pending.insert(ins.args[0]);
    while(!pending.empty()){
        auto it=pending.begin();auto name=*it;pending.erase(it);
        if(!seen.insert(name).second)continue;
        for(const auto& ins:program.functions.at(name).code){
            if(ins.op=="ASYNCMAP"||ins.op=="ASYNCBEGIN"||ins.op=="ASYNCEND"||ins.op=="PRINT"||ins.op=="UNTRUST")
                bad("async worker must not dispatch or perform I/O");
            if(ins.op=="CALL"){
                if(!program.functions.count(ins.args[0]))
                    bad("async worker must not call native capability");
                if(!seen.count(ins.args[0]))pending.insert(ins.args[0]);
            }
        }
    }
}

Program load(std::istream& input) {
    // Read a bounded buffer before splitting, since std::getline alone may
    // allocate an arbitrarily long hostile line.
    std::string text;
    std::array<char,8192> block{};
    while (input) {
        input.read(block.data(), static_cast<std::streamsize>(block.size()));
        auto count = static_cast<std::size_t>(input.gcount());
        if (count > MAX_BYTECODE_INPUT - text.size()) bad("file size limit exceeded");
        text.append(block.data(), count);
    }
    if (input.bad() || (!input.eof() && input.fail())) bad("bytecode input read failure");
    std::istringstream stream(std::move(text));
    std::string line;
    std::size_t line_count=0, instruction_count=0;
    Program program;
    Function current;
    bool active=false, done=false;
    if (!std::getline(stream, line, '\n')) bad("missing or unsupported header");
    const auto header=tokenize(line);
    if(header.size()!=2 || header[0]!="VANTA-BC" || (header[1]!="2" && header[1]!="3"))
        bad("missing or unsupported header");
    ++line_count;
    while (std::getline(stream, line, '\n')) {
        if (++line_count > MAX_LINES) bad("line count limit exceeded");
        auto parts = tokenize(std::move(line));
        if (done) bad("trailing content after DONE");
        if (parts.empty()) bad("blank bytecode line");
        const auto& op = parts[0];
        if (op == "FUNC") {
            if (active || parts.size() < 5 || program.functions.size() >= MAX_FUNCTIONS)
                bad("invalid function header");
            current = Function{};
            current.name=parts[1]; current.argc=num(parts[2]); current.locals=num(parts[3]);
            current.result=parts[4];
            if (current.argc > MAX_PARAMS || current.locals < current.argc ||
                current.locals > MAX_LOCALS || parts.size()-5 != current.argc)
                bad("invalid function header signature");
            current.params.assign(parts.begin()+5, parts.end());
            active=true;
        } else if (op == "END") {
            if (!active || parts.size() != 1) bad("unexpected END");
            auto name = current.name;
            if (!program.functions.emplace(name, std::move(current)).second)
                bad("duplicate function");
            active=false;
        } else if (op == "DONE") {
            if (active || parts.size() != 1) bad("unexpected DONE");
            done=true;
        } else {
            if (!active || ++instruction_count > MAX_INSTRUCTIONS)
                bad("unexpected instruction or instruction limit exceeded");
            current.code.push_back({op, std::vector<std::string>(parts.begin()+1, parts.end())});
        }
    }
    if (!done || active) bad("missing DONE or END");
    verify(program);
    return program;
}
} // namespace vvm
