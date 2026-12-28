#include "register_vm.hpp"
#include <iostream>
#include <sstream>
#include <random>
#include <functional>

using namespace vvm;
using reg=vvm::register_vm::Prepared;
namespace {
int passed=0;
void check(bool ok,const std::string& msg){if(!ok)throw std::runtime_error("failed: "+msg);++passed;}
Instr ins(std::string op,std::initializer_list<std::string> args={}){return {std::move(op),args};}
Function fn(std::string name,std::initializer_list<Instr> code,
            std::string result,std::vector<std::string> params={},std::size_t locals=0){
    return {std::move(name),params.size(),locals,std::move(result),std::move(params),code};
}
Program base(){
    Program p;p.functions["main"]=fn("main",{ins("PUSHU"),ins("RET")},"Unit");return p;
}
HostValue integer(std::int64_t n){HostValue v;v.kind=HostValue::Kind::Int;v.integer=n;return v;}
HostValue floating(double n){HostValue v;v.kind=HostValue::Kind::Float;v.number=n;return v;}
HostValue boolean(bool b){HostValue v;v.kind=HostValue::Kind::Bool;v.boolean=b;return v;}
HostValue string(std::string text){HostValue v;v.kind=HostValue::Kind::String;v.text=std::move(text);return v;}
std::string describe(const HostValue& v){
    switch(v.kind){
        case HostValue::Kind::Int:return "Int:"+std::to_string(v.integer);
        case HostValue::Kind::Float:return "Float:"+float_text(v.number);
        case HostValue::Kind::Bool:return v.boolean?"Bool:true":"Bool:false";
        case HostValue::Kind::Unit:return "Unit";
        case HostValue::Kind::String:return "String:"+v.text;
        default:return "unexpected";
    }
}
template<class F> std::string outcome(F f){
    try{return describe(f());}catch(const Error&e){return "error:"+std::string(e.what());}
}
void rejects(const std::function<void()>& f,const std::string& text,const std::string& label){
    bool matched=false;try{f();}catch(const Error&e){matched=std::string(e.what()).find(text)!=std::string::npos;}
    check(matched,label);
}
void differential(const Program& p,const std::string& entry,const std::vector<HostValue>& args,
                  std::size_t max_steps,const std::string& label){
    auto vm=prepare(p);auto r=reg::prepare(p,entry);
    for(std::uint64_t fuel=1;fuel<=max_steps;++fuel){
        Limits lim;lim.steps=fuel;
        auto before=outcome([&]{std::ostringstream out;return invoke(vm,entry,args,out,lim);});
        auto after=outcome([&]{return r.invoke(args,lim);});
        check(before==after,label+" fuel "+std::to_string(fuel)+" expected "+before+" got "+after);
    }
}
}
int main(){
    try{
        auto p=base();
        // Full scalar loop (not merely a pattern-specific local-store instruction).
        p.functions["sum"]=fn("sum",{
            ins("PUSHI",{"0"}),ins("STORE",{"1"}),ins("PUSHI",{"0"}),ins("STORE",{"2"}),
            ins("LOAD",{"2"}),ins("LOAD",{"0"}),ins("LT"),ins("JF",{"21"}),
            ins("LOAD",{"1"}),ins("LOAD",{"2"}),ins("PUSHI",{"3"}),ins("MUL"),ins("ADD"),ins("STORE",{"1"}),
            ins("LOAD",{"2"}),ins("PUSHI",{"1"}),ins("ADD"),ins("STORE",{"2"}),ins("JMP",{"4"}),
            ins("PUSHI",{"0"}),ins("POP"),ins("LOAD",{"1"}),ins("RET")
        },"Int",{"Int"},3);
        auto r=reg::prepare(p,"sum");
        check(r.function_count()==1&&r.instruction_count()==23,"fixed register preparation");
        check(r.invoke({integer(100)}).integer==14850,"scalar loop");
        differential(p,"sum",{integer(4)},100,"loop and stores");
        differential(p,"sum",{integer(0)},30,"zero-iteration branch");
        // A live caller operand crosses a recursive function invocation.
        p.functions["fact"]=fn("fact",{
            ins("LOAD",{"0"}),ins("PUSHI",{"1"}),ins("LE"),ins("JF",{"6"}),
            ins("PUSHI",{"1"}),ins("RET"),
            ins("LOAD",{"0"}),ins("LOAD",{"0"}),ins("PUSHI",{"1"}),ins("SUB"),
            ins("CALL",{"fact","1"}),ins("MUL"),ins("RET")
        },"Int",{"Int"},1);
        auto fact=reg::prepare(p,"fact");
        check(fact.invoke({integer(8)}).integer==40320,"recursive calls borrow fixed register inputs");
        differential(p,"fact",{integer(4)},120,"recursive calls");
        differential(p,"fact",{integer(21)},600,"overflow in deep recursion");
        auto vm=prepare(p);
        for(std::size_t n=1;n<=10;++n){
            Limits lim;lim.frame_depth=n;
            auto before=outcome([&]{std::ostringstream out;return invoke(vm,"fact",{integer(8)},out,lim);});
            auto after=outcome([&]{return fact.invoke({integer(8)},lim);});
            check(before==after,"exact nested frame depth");
            lim=Limits{};lim.stack_items=n;
            before=outcome([&]{std::ostringstream out;return invoke(vm,"fact",{integer(8)},out,lim);});
            after=outcome([&]{return fact.invoke({integer(8)},lim);});
            check(before==after,"global live operand limit");
        }
        // Non-empty stack join, boolean EQ/NE and arbitrary expression
        // register reuse (both branch paths write the same logical slot).
        p.functions["choose"]=fn("choose",{
            ins("LOAD",{"0"}),ins("JT",{"5"}),ins("PUSHI",{"7"}),ins("JMP",{"6"}),ins("PUSHI",{"99"}),
            ins("PUSHI",{"3"}),ins("DUP"),ins("PUSHI",{"2"}),ins("ADD"),ins("MUL"),ins("RET")
        },"Int",{"Bool"},1);
        auto choose=reg::prepare(p,"choose");
        check(choose.invoke({boolean(true)}).integer==15,"nonempty register join true");
        check(choose.invoke({boolean(false)}).integer==63,"nonempty register join false");
        differential(p,"choose",{boolean(true)},25,"true branch and duplicate");
        differential(p,"choose",{boolean(false)},25,"false branch and duplicate");
        p.functions["logic"]=fn("logic",{
            ins("LOAD",{"0"}),ins("PUSHB",{"1"}),ins("EQ"),ins("NOT"),
            ins("LOAD",{"1"}),ins("NE"),ins("RET")
        },"Bool",{"Bool","Bool"},2);
        for(bool a:{false,true})for(bool b:{false,true})
            differential(p,"logic",{boolean(a),boolean(b)},25,"scalar comparisons charge printable fuel");
        p.functions["num"]=fn("num",{
            ins("LOAD",{"0"}),ins("LOAD",{"1"}),ins("MOD"),ins("NEG"),ins("RET")
        },"Int",{"Int","Int"},2);
        constexpr auto lo=std::numeric_limits<std::int64_t>::min(),hi=std::numeric_limits<std::int64_t>::max();
        for(auto a:{lo,hi,std::int64_t(-17),std::int64_t(17)})
            for(auto b:{lo,hi,std::int64_t(-3),std::int64_t(-1),std::int64_t(0),std::int64_t(3)})
                differential(p,"num",{integer(a),integer(b)},16,"checked signed modulo and negate");
        p.functions["pass"]=fn("pass",{ins("LOAD",{"0"}),ins("RET")},"Unit",{"Unit"},1);
        p.functions["zero"]=fn("zero",{ins("PUSHU"),ins("RET")},"Unit");
        p.functions["unit"]=fn("unit",{
            ins("CALL",{"zero","0"}),ins("CALL",{"pass","1"}),ins("RET")
        },"Unit");
        differential(p,"unit",{},25,"zero-arity and Unit calls");

        // Catch guest Int payloads across calls, discard live expression
        // operands, bound handlers and release nested call depth on unwind.
        p.functions["boom"]=fn("boom",{ins("LOAD",{"0"}),ins("THROW")},"Int",{"Int"},1);
        p.functions["caught"]=fn("caught",{ins("TRY",{"8"}),ins("PUSHI",{"10"}),ins("PUSHI",{"7"}),
            ins("CALL",{"boom","1"}),ins("ADD"),ins("POP"),ins("ENDTRY"),ins("JMP",{"9"}),
            ins("RET"),ins("PUSHI",{"0"}),ins("RET")},"Int");
        differential(p,"caught",{},40,"throw across a live caller expression");
        p.functions["repeat_catch"]=fn("repeat_catch",{ins("PUSHI",{"0"}),ins("STORE",{"0"}),
            ins("LOAD",{"0"}),ins("PUSHI",{"50"}),ins("LT"),ins("JF",{"18"}),
            ins("TRY",{"12"}),ins("PUSHI",{"1"}),ins("CALL",{"boom","1"}),
            ins("POP"),ins("ENDTRY"),ins("JMP",{"13"}),ins("POP"),
            ins("LOAD",{"0"}),ins("PUSHI",{"1"}),ins("ADD"),ins("STORE",{"0"}),
            ins("JMP",{"2"}),ins("LOAD",{"0"}),ins("RET")},"Int",{},1);
        auto repeated=reg::prepare(p,"repeat_catch");Limits unwind_limit;unwind_limit.frame_depth=2;unwind_limit.stack_items=3;
        check(repeated.invoke({},unwind_limit).integer==50,"unwinding releases frame and live slot budgets");
        p.functions["fatal"]=fn("fatal",{ins("TRY",{"8"}),ins("PUSHI",{"9223372036854775807"}),
            ins("PUSHI",{"1"}),ins("ADD"),ins("POP"),ins("ENDTRY"),ins("PUSHI",{"0"}),ins("RET"),ins("RET")},"Int");
        differential(p,"fatal",{},25,"fatal overflow cannot be caught");
        differential(p,"boom",{integer(777)},15,"uncaught throw sanitization");
        p.functions["nested_throw"]=fn("nested_throw",{ins("TRY",{"9"}),ins("TRY",{"5"}),
            ins("PUSHI",{"42"}),ins("THROW"),ins("ENDTRY"),ins("THROW"),ins("ENDTRY"),
            ins("PUSHI",{"0"}),ins("RET"),ins("RET")},"Int");
        differential(p,"nested_throw",{},25,"nested handler rethrow");

        // A deterministic random arithmetic mix exercises explicit register
        // operands and trap-before-fuel behavior on Int64 boundaries.
        p.functions["mix"]=fn("mix",{
            ins("LOAD",{"0"}),ins("LOAD",{"1"}),ins("ADD"),ins("LOAD",{"0"}),ins("SUB"),
            ins("PUSHI",{"3"}),ins("MUL"),ins("PUSHI",{"17"}),ins("MOD"),
            ins("PUSHI",{"0"}),ins("GT"),ins("RET")
        },"Bool",{"Int","Int"},2);
        auto mix=reg::prepare(p,"mix");vm=prepare(p);
        std::mt19937_64 rng(449);
        std::uniform_int_distribution<std::int64_t> full(lo,hi),narrow(-1000000,1000000);
        for(unsigned i=0;i<300;++i){
            auto a=integer(i%2?full(rng):narrow(rng)),b=integer(i%2?full(rng):narrow(rng));
            Limits lim;lim.steps=1+rng()%25;
            const auto expected=outcome([&]{std::ostringstream out;return invoke(vm,"mix",{a,b},out,lim);});
            check(outcome([&]{return mix.invoke({a,b},lim);})==expected,"random scalar differential");
        }
        // Immutable nested lists can traverse internal call signatures,
        // alias safely, compare structurally, and flatten chunked literals.
        p.functions["mkrows"]=fn("mkrows",{ins("PUSHI",{"4"}),ins("PUSHI",{"5"}),ins("LIST",{"2"}),
            ins("PUSHI",{"9"}),ins("LIST",{"1"}),ins("LIST",{"2"}),ins("RET")},"List[List[Int]]");
        p.functions["cell"]=fn("cell",{ins("LOAD",{"0"}),ins("PUSHI",{"0"}),ins("INDEX"),
            ins("LOAD",{"1"}),ins("INDEX"),ins("RET")},"Int",{"List[List[Int]]","Int"},2);
        p.functions["nested_list"]=fn("nested_list",{ins("CALL",{"mkrows","0"}),ins("LOAD",{"0"}),
            ins("CALL",{"cell","2"}),ins("RET")},"Int",{"Int"},1);
        for(auto ix:{0,1,2,-1})differential(p,"nested_list",{integer(ix)},100,"nested list internal calls");
        p.functions["list_eq"]=fn("list_eq",{ins("CALL",{"mkrows","0"}),ins("CALL",{"mkrows","0"}),
            ins("EQ"),ins("RET")},"Bool");
        differential(p,"list_eq",{},100,"deep list equality");
        p.functions["flat"]=fn("flat",{ins("PUSHI",{"1"}),ins("LIST",{"1"}),ins("LIST",{"0"}),
            ins("PUSHI",{"2"}),ins("PUSHI",{"3"}),ins("LIST",{"2"}),ins("LISTFLAT",{"3"}),ins("LEN"),ins("RET")},"Int");
        differential(p,"flat",{},100,"chunked flat list");
        auto flat=reg::prepare(p,"flat");Limits listlim;listlim.list_items=2;
        rejects([&]{flat.invoke({},listlim);},"collection length","flattened list bound");
        rejects([&]{(void)reg::prepare(p,"mkrows");},"scalar result","list cannot cross host ABI");

        // Verification is mandatory, including unreachable malformed VBC.
        auto malformed=p;malformed.functions["sum"].code[14].args={"4096"};
        rejects([&]{(void)reg::prepare(malformed,"sum");},"invalid bytecode","mandatory verifier");
        malformed=p;malformed.functions["bad"]=fn("bad",{ins("JMP",{"0"}),ins("LOAD",{"1"})},"Unit");
        rejects([&]{(void)reg::prepare(malformed,"sum");},"invalid bytecode","verify unrelated malformed unreachable instruction");
        p.functions["float"]=fn("float",{ins("PUSHF",{"1.25"}),ins("RET")},"Float");
        differential(p,"float",{},10,"float constant");
        p.functions["div"]=fn("div",{ins("PUSHI",{"1"}),ins("PUSHI",{"2"}),ins("DIV"),ins("POP"),ins("PUSHU"),ins("RET")},"Unit");
        differential(p,"div",{},20,"Int division to Float");
        p.functions["ratio"]=fn("ratio",{ins("LOAD",{"0"}),ins("LOAD",{"1"}),ins("DIV"),ins("RET")},"Float",{"Int","Int"},2);
        for(auto a:{lo,hi,std::int64_t(0),std::int64_t(9007199254740993)})
            for(auto b:{lo,hi,std::int64_t(0),std::int64_t(-1),std::int64_t(3)})
                differential(p,"ratio",{integer(a),integer(b)},20,"exact Int division");
        p.functions["float_neg"]=fn("float_neg",{ins("LOAD",{"0"}),ins("NEG"),ins("RET")},"Float",{"Float"},1);
        differential(p,"float_neg",{floating(0.0)},20,"signed zero");
        p.functions["float_mixed"]=fn("float_mixed",{ins("LOAD",{"0"}),ins("LOAD",{"1"}),ins("ADD"),ins("PUSHF",{"-2.0"}),ins("MUL"),ins("RET")},"Float",{"Float","Int"},2);
        differential(p,"float_mixed",{floating(0.125),integer(10)},20,"mixed floating arithmetic");
        differential(p,"float_mixed",{floating(std::numeric_limits<double>::max()),integer(1)},25,"finite result guard");
        p.functions["float_cmp"]=fn("float_cmp",{ins("LOAD",{"0"}),ins("LOAD",{"1"}),ins("GT"),ins("RET")},"Bool",{"Int","Float"},2);
        differential(p,"float_cmp",{integer(9007199254740993LL),floating(9007199254740992.0)},20,"exact mixed comparison");
        p.functions["float_eq"]=fn("float_eq",{ins("LOAD",{"0"}),ins("LOAD",{"1"}),ins("EQ"),ins("RET")},"Bool",{"Int","Float"},2);
        differential(p,"float_eq",{integer(9007199254740993LL),floating(9007199254740992.0)},20,"exact mixed equality");
        differential(p,"float_eq",{integer(0),floating(-0.0)},20,"negative zero equality");
        p.functions["subnormal"]=fn("subnormal",{ins("PUSHF",{"5e-324"}),ins("RET")},"Float");
        differential(p,"subnormal",{},10,"finite representable subnormal");
        // Text literals/arguments remain immutable, UTF-8 scalar-validated,
        // and byte limits apply before allocation. Taint cannot reach a host return.
        p.functions["jointext"]=fn("jointext",{ins("LOAD",{"0"}),ins("PUSHS",{"e29883"}),ins("ADD"),ins("RET")},"String",{"String"},1);
        p.functions["textlen"]=fn("textlen",{ins("CALL",{"jointext","1"}),ins("LEN"),ins("RET")},"Int",{"String"},1);
        // Load the argument before the internal call.
        p.functions["textlen"].code.insert(p.functions["textlen"].code.begin(),ins("LOAD",{"0"}));
        p.functions["textcmp"]=fn("textcmp",{ins("LOAD",{"0"}),ins("LOAD",{"1"}),ins("LT"),ins("RET")},"Bool",{"String","String"},2);
        p.functions["texteq"]=fn("texteq",{ins("LOAD",{"0"}),ins("LOAD",{"1"}),ins("EQ"),ins("RET")},"Bool",{"String","String"},2);
        const auto utf=string(std::string("A\0",2)+"\xc3\xa9");
        differential(p,"jointext",{utf},25,"immutable Unicode text");
        differential(p,"textlen",{utf},30,"code point count across internal return");
        differential(p,"textcmp",{string(std::string(130,'a')),string(std::string(130,'b'))},25,"ordered string comparison");
        differential(p,"texteq",{string(std::string(130,'a')),string(std::string(130,'a'))},30,"string equality fuel");
        differential(p,"jointext",{string("\xed\xa0\x80")},25,"invalid UTF8 host argument");
        auto jointext=reg::prepare(p,"jointext");Limits textlim;textlim.string_bytes=3;
        rejects([&]{jointext.invoke({string("x")},textlim);},"string byte limit","concat bound");
        textlim=Limits{};textlim.output_bytes=3;
        rejects([&]{jointext.invoke({string("x")},textlim);},"output budget","text return bound");
        p.functions["taint"]=fn("taint",{ins("LOAD",{"0"}),ins("UNTRUST"),ins("RET")},"UntrustedString",{"String"},1);
        p.functions["discard_taint"]=fn("discard_taint",{ins("LOAD",{"0"}),ins("CALL",{"taint","1"}),ins("POP"),ins("PUSHB",{"1"}),ins("RET")},"Bool",{"String"},1);
        differential(p,"discard_taint",{string("secret")},30,"opaque taint carried without exposing bytes");
        rejects([&]{reg::prepare(p,"taint");},"scalar result","opaque taint cannot cross host boundary");
        auto malicious=p;
        malicious.functions["badtaint"]=fn("badtaint",{ins("PUSHS",{"78"}),ins("UNTRUST"),ins("LIST",{"1"}),ins("PRINT"),ins("RET")},"Unit");
        rejects([&]{reg::prepare(malicious,"badtaint");},"cannot print opaque","raw bytecode cannot render nested taint");

        p.functions["out"]=fn("out",{ins("PUSHS",{"78"}),ins("PUSHB",{"1"}),ins("PUSHF",{"1.25"}),
            ins("LIST",{"1"}),ins("PRINT"),ins("POP"),ins("PRINT"),ins("POP"),ins("PRINT"),ins("RET")},"Unit");
        auto outreg=reg::prepare(p,"out");auto outstack=prepare(p);
        for(std::uint64_t fuel=1;fuel<=40;++fuel){
            Limits limit;limit.steps=fuel;
            std::ostringstream a,b;
            auto av=outcome([&]{return invoke(outstack,"out",{},a,limit);});
            auto bv=outcome([&]{return outreg.invoke({},b,limit);});
            check(av==bv&&a.str()==b.str(),"bounded PRINT differential fuel");
        }
        std::ostringstream printed;outreg.invoke({},printed);
        check(printed.str()=="[1.25]\ntrue\nx\n","explicit output sink preserves print formatting");
        rejects([&]{outreg.invoke({});},"requires output sink","no implicit output sink");
        Limits outputlim;outputlim.output_bytes=7;
        std::ostringstream partial;
        rejects([&]{outreg.invoke({},partial,outputlim);},"output budget","cumulative print budget");
        check(partial.str()=="[1.25]\n","no truncated print on output exhaustion");

        // Record storage is independently type/bounds checked; public ABI
        // never accepts opaque record or sorted-index handles.
        p.functions["mkrecord"]=fn("mkrecord",{ins("CALL",{"__v8_recEmpty","0"}),ins("PUSHS",{"6162"}),
            ins("CALL",{"__v8_recPushString","2"}),ins("CALL",{"__v8_recEmpty","0"}),ins("PUSHI",{"3"}),
            ins("CALL",{"__v8_recPushInt","2"}),ins("CALL",{"__v8_recPushRecord","2"}),ins("RET")},"RecordValue");
        p.functions["readrecord"]=fn("readrecord",{ins("CALL",{"mkrecord","0"}),ins("PUSHI",{"1"}),
            ins("CALL",{"__v8_recGetRecord","2"}),ins("PUSHI",{"0"}),ins("CALL",{"__v8_recGetInt","2"}),ins("RET")},"Int");
        differential(p,"readrecord",{},80,"record storage and native signature");
        p.functions["recordwrongfield"]=fn("recordwrongfield",{ins("CALL",{"mkrecord","0"}),ins("LOAD",{"0"}),
            ins("CALL",{"__v8_recGetBool","2"}),ins("RET")},"Bool",{"Int"},1);
        differential(p,"recordwrongfield",{integer(0)},100,"record field type mismatch");
        differential(p,"recordwrongfield",{integer(-1)},100,"record field bounds");
        rejects([&]{reg::prepare(p,"mkrecord");},"scalar result","opaque record cannot cross host boundary");
        p.functions["native"]=fn("native",{ins("PUSHI",{"8"}),ins("PUSHI",{"2"}),ins("PUSHI",{"4"}),ins("LIST",{"3"}),
            ins("CALL",{"sortInts","1"}),ins("CALL",{"sortedInts","1"}),ins("PUSHI",{"4"}),
            ins("CALL",{"sortedSearch","2"}),ins("RET")},"Int");
        differential(p,"native",{},100,"native checked sort and sorted search");
        p.functions["top"]=fn("top",{ins("PUSHI",{"8"}),ins("PUSHI",{"2"}),ins("PUSHI",{"4"}),ins("LIST",{"3"}),
            ins("LOAD",{"0"}),ins("CALL",{"topInts","2"}),ins("PUSHI",{"0"}),ins("INDEX"),ins("RET")},"Int",{"Int"},1);
        for(auto n:{0,1,3,-1})differential(p,"top",{integer(n)},80,"bounded top-k native");
        p.functions["hexRoundTrip"]=fn("hexRoundTrip",{ins("LOAD",{"0"}),ins("CALL",{"bytesFromHex","1"}),
            ins("CALL",{"bytesToHex","1"}),ins("RET")},"String",{"String"},1);
        for(auto t:{"00FF7a","","123","zz"})differential(p,"hexRoundTrip",{string(t)},50,"hex byte roundtrip and validation");
        for(auto codec:{"utf8","ascii","latin1"}){
            auto name=std::string(codec)+"RoundTrip";
            p.functions[name]=fn(name,{ins("LOAD",{"0"}),ins("CALL",{std::string(codec)+"Encode","1"}),
                ins("CALL",{std::string(codec)+"Decode","1"}),ins("RET")},"String",{"String"},1);
            for(auto t:{"ASCII","é","☃",""})differential(p,name,{string(t)},40,"explicit encoding roundtrip");
        }
        p.functions["byteRead"]=fn("byteRead",{ins("PUSHS",{"30306666"}),ins("CALL",{"bytesFromHex","1"}),
            ins("LOAD",{"0"}),ins("CALL",{"byteAt","2"}),ins("RET")},"Int",{"Int"},1);
        for(auto n:{-1,0,1,2})differential(p,"byteRead",{integer(n)},40,"byte index bounds");
        p.functions["byteLen"]=fn("byteLen",{ins("LOAD",{"0"}),ins("CALL",{"utf8Encode","1"}),
            ins("CALL",{"byteLength","1"}),ins("RET")},"Int",{"String"},1);
        differential(p,"byteLen",{string("é☃")},50,"UTF8 byte length");
        p.functions["invalidUTF8"]=fn("invalidUTF8",{ins("LOAD",{"0"}),ins("CALL",{"bytesFromHex","1"}),
            ins("CALL",{"utf8Decode","1"}),ins("RET")},"String",{"String"},1);
        for(auto t:{"c080","f4908080","edb080","c3"})differential(p,"invalidUTF8",{string(t)},40,"invalid UTF8 trap");
        p.functions["opaqueBytes"]=fn("opaqueBytes",{ins("PUSHS",{"3030"}),ins("CALL",{"bytesFromHex","1"}),
            ins("RET")},"Bytes");
        rejects([&]{reg::prepare(p,"opaqueBytes");},"scalar result","bytes remain opaque host handles");
        p.functions["square"]=fn("square",{ins("LOAD",{"0"}),ins("LIST",{"1"}),
            ins("CALL",{"parallelSquares","1"}),ins("PUSHI",{"0"}),ins("INDEX"),ins("RET")},"Int",{"Int"},1);
        for(auto n:{std::int64_t{0},std::int64_t{-7},std::int64_t{3037000500LL},INT64_MIN})differential(p,"square",{integer(n)},40,"parallel square overflow and order");
        p.functions["pack"]=fn("pack",{ins("PUSHI",{"-32769"}),ins("PUSHI",{"32768"}),ins("PUSHI",{"7"}),
            ins("LIST",{"3"}),ins("CALL",{"packInts","1"}),ins("RET")},"PackedInts");
        p.functions["wireRoundTrip"]=fn("wireRoundTrip",{ins("CALL",{"pack","0"}),ins("CALL",{"packedSerialize","1"}),
            ins("CALL",{"packedDeserialize","1"}),ins("CALL",{"packedToList","1"}),ins("LOAD",{"0"}),ins("INDEX"),ins("RET")},"Int",{"Int"},1);
        for(auto n:{-1,0,1,2,3})differential(p,"wireRoundTrip",{integer(n)},80,"packed frame sharing and materialize");
        p.functions["wireBad"]=fn("wireBad",{ins("LOAD",{"0"}),ins("CALL",{"bytesFromHex","1"}),
            ins("CALL",{"packedDeserialize","1"}),ins("CALL",{"packedCount","1"}),ins("RET")},"Int",{"String"},1);
        for(auto t:{"","56404b31","56504b3101000000010000000000000000"})differential(p,"wireBad",{string(t)},40,"malformed packed frame");
        p.functions["packedWidthTest"]=fn("packedWidthTest",{ins("CALL",{"pack","0"}),ins("CALL",{"packedWidth","1"}),ins("RET")},"Int");
        differential(p,"packedWidthTest",{},50,"signed packed width");
        for(auto native:{"packedSum","packedSumSquares","packedVectorSum","packedVectorSumSquares"}){
            const auto name=std::string("test_")+native;
            p.functions[name]=fn(name,{ins("CALL",{"pack","0"}),ins("CALL",{native,"1"}),ins("RET")},"Int");
            differential(p,name,{},60,"packed reduction");
        }
        p.functions["packed_at"]=fn("packed_at",{ins("CALL",{"pack","0"}),ins("LOAD",{"0"}),
            ins("CALL",{"packedAt","2"}),ins("RET")},"Int",{"Int"},1);
        for(auto n:{-1,0,2,3})differential(p,"packed_at",{integer(n)},60,"packed index bounds");
        p.functions["vectorAdd"]=fn("vectorAdd",{ins("CALL",{"pack","0"}),ins("DUP"),
            ins("CALL",{"packedVectorAdd","2"}),ins("CALL",{"packedSum","1"}),ins("RET")},"Int");
        differential(p,"vectorAdd",{},80,"packed vector add");
        for(auto native:{"packedDot","packedParallelDot"}){
            auto name=std::string("test_")+native;
            p.functions[name]=fn(name,{ins("CALL",{"pack","0"}),ins("DUP"),ins("CALL",{native,"2"}),ins("RET")},"Int");
            differential(p,name,{},70,"packed dot");
        }
        p.functions["where"]=fn("where",{ins("CALL",{"pack","0"}),ins("DUP"),ins("PUSHI",{"4"}),ins("PUSHI",{"8"}),
            ins("CALL",{"packedSumWhere","4"}),ins("RET")},"Int");
        differential(p,"where",{},70,"columnar filter sum");
        p.functions["codec_backend"]=fn("codec_backend",{ins("CALL",{"simdBackend","0"}),ins("RET")},"String");
        differential(p,"codec_backend",{},15,"SIMD backend");
        for(auto codec:{"gzip","zstd"}){
            auto c=std::string(codec),name=c+"RoundTrip";
            p.functions[name]=fn(name,{ins("LOAD",{"0"}),ins("CALL",{"utf8Encode","1"}),ins("PUSHI",{"1"}),
                ins("CALL",{c+"Compress","2"}),ins("LOAD",{"1"}),ins("CALL",{c+"Decompress","2"}),
                ins("CALL",{"utf8Decode","1"}),ins("RET")},"String",{"String","Int"},2);
            differential(p,name,{string("hello é"),integer(20)},60,"bounded compression roundtrip");
            differential(p,name,{string("hello é"),integer(1)},50,"compression expansion trap");
            Limits lim;lim.allocation_bytes=256;
            rejects([&]{reg::prepare(p,name).invoke({string("hello"),integer(20)},lim);},"allocation budget","charge codec workspace");
            auto bad=c+"Bad";
            p.functions[bad]=fn(bad,{ins("LOAD",{"0"}),ins("CALL",{"bytesFromHex","1"}),ins("PUSHI",{"20"}),
                ins("CALL",{c+"Decompress","2"}),ins("CALL",{"byteLength","1"}),ins("RET")},"Int",{"String"},1);
            differential(p,bad,{string("abcd")},40,"malformed compression trap");
        }
        p.functions["packPagesTest"]=fn("packPagesTest",{ins("CALL",{"pack","0"}),ins("PUSHI",{"4096"}),ins("PUSHI",{"4096"}),
            ins("PUSHI",{"1"}),ins("CALL",{"packPages","4"}),ins("RET")},"PagedPacked");
        p.functions["pageAtTest"]=fn("pageAtTest",{ins("CALL",{"packPagesTest","0"}),ins("LOAD",{"0"}),
            ins("CALL",{"pagedAt","2"}),ins("RET")},"Int",{"Int"},1);
        for(auto n:{-1,0,1,2,3})differential(p,"pageAtTest",{integer(n)},250,"bounded paged access");
        p.functions["pageCountTest"]=fn("pageCountTest",{ins("CALL",{"packPagesTest","0"}),ins("CALL",{"pagedCount","1"}),ins("RET")},"Int");
        differential(p,"pageCountTest",{},150,"paged count");
        rejects([&]{reg::prepare(p,"pack");},"scalar result","packed remains opaque at host boundary");
        rejects([&]{reg::prepare(p,"packPagesTest");},"scalar result","paged remains opaque at host boundary");
        p.functions["asyncWorker"]=fn("asyncWorker",{ins("LOAD",{"0"}),ins("RET")},"Int",{"Int"},1);
        p.functions["opaque"]=fn("opaque",{ins("PUSHI",{"1"}),ins("LIST",{"1"}),ins("ASYNCMAP",{"asyncWorker"}),
            ins("POP"),ins("PUSHU"),ins("RET")},"Unit");
        rejects([&]{(void)reg::prepare(p,"opaque");},"unsupported opcode","no implicit async fallback");
        p.functions["unreachable"]=fn("unreachable",{ins("PUSHU"),ins("RET"),ins("PUSHI",{"1"}),
            ins("LIST",{"1"}),ins("ASYNCMAP",{"asyncWorker"}),ins("POP")},"Unit");
        rejects([&]{(void)reg::prepare(p,"unreachable");},"unsupported opcode","unsupported unreachable opcode rejected within graph");
        auto good=reg::prepare(p,"sum");
        check(good.invoke({integer(5)}).integer==30,"unsupported unrelated graph accepted but not executed");
        rejects([&]{good.invoke({boolean(true)});},"argument type mismatch","host type check");
        rejects([&]{good.invoke({});},"argument count mismatch","host arity check");
        Limits lim;lim.allocation_bytes=1;
        rejects([&]{good.invoke({integer(5)},lim);},"allocation budget","register storage charged");
        std::atomic<bool> cancelled{true};lim=Limits{};lim.cancel=&cancelled;
        rejects([&]{good.invoke({integer(5)},lim);},"cancelled","pre-cancelled");
        p.functions["forever"]=fn("forever",{ins("JMP",{"0"})},"Unit");
        auto loop=reg::prepare(p,"forever");lim=Limits{};lim.steps=50'000'000;lim.timeout_ms=1;
        rejects([&]{loop.invoke({},lim);},"cancelled","cooperative timeout");
        lim=Limits{};lim.steps=10;
        rejects([&]{loop.invoke({},lim);},"step budget","loop fuel");
        std::cout<<"register VM test checks: "<<passed<<"\n";
    }catch(const std::exception& e){
        std::cerr<<e.what()<<"\n";return 1;
    }
}
