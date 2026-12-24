#include "vvm.hpp"

#include <iostream>
#include <sstream>
#include <string>
#include <functional>
#include <vector>
#include <array>
#include <algorithm>
#include <locale>

namespace {
struct AlteredWhitespace : std::ctype<char> {
    static const mask* table() {
        static const auto masks=[] {
            std::array<mask,table_size> out{};
            std::copy_n(classic_table(),table_size,out.begin());
            out['$']|=space;
            out[' ']=static_cast<mask>(out[' ']&~space);
            return out;
        }();
        return masks.data();
    }
    AlteredWhitespace():std::ctype<char>(table()){}
};
struct LocaleGuard {
    std::locale old=std::locale();
    LocaleGuard(){std::locale::global(std::locale(old,new AlteredWhitespace));}
    ~LocaleGuard(){std::locale::global(old);}
};
std::size_t passed=0;
void require(bool result) {
    if (!result) throw std::runtime_error("test assertion failed");
}
vvm::Program parse(const std::string& text) {
    std::istringstream is(text);
    return vvm::load(is);
}
std::string program(const std::string& code, const std::string& result="Unit", int locals=0) {
    return "VANTA-BC 2\nFUNC main 0 "+std::to_string(locals)+" "+result+"\n"+code+"END\nDONE\n";
}
void accepts(const std::string& text) {
    auto p=parse(text); vvm::verify(p);
}
void rejects(const std::string& text) {
    bool rejected=false;
    try { accepts(text); } catch (const vvm::Error&) { rejected=true; }
    require(rejected);
}
void test(const char* name, const std::function<void()>& body) {
    try { body(); ++passed; std::cout<<"PASS "<<name<<'\n'; }
    catch (const std::exception& e) {
        std::cerr<<"FAIL "<<name<<": "<<e.what()<<'\n';
        throw;
    }
}
}
int main() {
    try {
        test("valid integer and Unit programs", []{
            accepts(program("PUSHU\nRET\n"));
            accepts(program("PUSHI -9223372036854775808\nRET\n","Int"));
            accepts(program("PUSHI 9223372036854775807\nRET\n","Int"));
        });
        test("VBC grammar independent of host locale", []{
            LocaleGuard changed;
            accepts(program("PUSHI 42\nRET\n","Int"));
            accepts("VANTA-BC\t3\r\nFUNC main 0 0 Unit\r\nPUSHU\r\nRET\r\nEND\r\nDONE\r\n");
            rejects("VANTA-BC$3\nFUNC$main$0$0$Unit\nPUSHU\nRET\nEND\nDONE\n");
        });
        test("valid call and typed signatures", []{
            auto p=parse("VANTA-BC 2\nFUNC helper 1 1 List[Int] List[Int]\nLOAD 0\nRET\nEND\n"
                         "FUNC main 0 0 Unit\nPUSHI 3\nLIST 1\nCALL helper 1\nCALL sortInts 1\nPRINT\nRET\nEND\nDONE\n");
            require(vvm::arity(p,"helper")==1 && vvm::arity(p,"binarySearch")==2);
        });
        test("valid conditional and loop CFG", []{
            accepts(program("PUSHB 1\nJF 4\nPUSHI 1\nJMP 5\nPUSHI 2\nPOP\nPUSHU\nRET\n"));
            accepts(program("PUSHB 1\nJT 0\nPUSHU\nRET\n"));
            accepts(program("JMP 0\n"));
        });
        test("valid Unicode and empty strings", []{
            // U+1F600 emoji, U+20AC euro, ASCII NUL, valid 2-byte U+0080.
            accepts(program("PUSHS F09F9880E282AC00C280\nPOP\nPUSHS -\nPOP\nPUSHU\nRET\n"));
            accepts(program("PUSHS 00\nRET\n","String"));
        });
        test("valid finite double and subnormal", []{
            accepts(program("PUSHF 1.25e+10\nRET\n","Float"));
            accepts(program("PUSHF 5e-324\nRET\n","Float"));
            accepts(program("PUSHF -0.0\nRET\n","Float"));
        });
        test("VBC3 and legacy VBC2 compatibility", []{
            auto current=program("PUSHU\nRET\n");
            current.replace(0,10,"VANTA-BC 3");
            accepts(current);
            rejects("VANTA-BC 4\nFUNC main 0 0 Unit\nPUSHU\nRET\nEND\nDONE\n");
        });
        test("malformed header and trailers", []{
            rejects("VANTA-BC 1\nFUNC main 0 0 Unit\nPUSHU\nRET\nEND\nDONE\n");
            rejects("VANTA-BC 2\nFUNC main 0 0 Unit\nPUSHU\nRET\nEND\n");
            rejects(program("PUSHU\nRET\n")+"JUNK\n");
            rejects(program("PUSHU\nRET\n")+"\n");
        });
        test("bad declarations and reserved names", []{
            rejects("VANTA-BC 2\nFUNC main 1 1 Unit Int\nPUSHU\nRET\nEND\nDONE\n");
            rejects(program("PUSHU\nRET\n","List[CredentialHandle]"));
            rejects("VANTA-BC 2\nFUNC main 0 0 Unit\nPUSHU\nRET\nEND\n"
                    "FUNC sortInts 1 1 List[Int] List[Int]\nLOAD 0\nRET\nEND\nDONE\n");
            rejects(program("PUSHU\nRET\n","List[List[]]"));
        });
        test("overflowing and malformed operands", []{
            rejects(program("PUSHI 9223372036854775808\nRET\n","Int"));
            rejects(program("PUSHI -9223372036854775809\nRET\n","Int"));
            rejects(program("PUSHI 12junk\nRET\n","Int"));
            rejects(program("PUSHF nan\nRET\n","Float"));
            rejects(program("PUSHF 1e309\nRET\n","Float"));
            rejects(program("PUSHF 1e-999\nRET\n","Float"));
            rejects(program("PUSHF +1\nRET\n","Float"));
            rejects(program("PUSHF 1e\nRET\n","Float"));
            rejects(program("PUSHB true\nRET\n","Bool"));
            rejects(program("PUSHU extra\nRET\n"));
        });
        test("invalid UTF8 and hex", []{
            for (auto bad : {"G1","1","C080","E08080","EDA080","F4908080","F5808080","E282","80"})
                rejects(program(std::string("PUSHS ")+bad+"\nRET\n","String"));
        });
        test("invalid slots, targets and calls", []{
            rejects(program("LOAD 0\nRET\n"));
            rejects(program("PUSHU\nSTORE 1\nPUSHU\nRET\n","Unit",1));
            rejects(program("JMP -1\n"));
            rejects(program("JMP 2\nRET\n"));
            rejects(program("CALL evil 0\nRET\n"));
            rejects(program("CALL sortInts 0\nRET\n"));
        });
        test("underflow and surplus return values", []{
            rejects(program("POP\nPUSHU\nRET\n"));
            rejects(program("PUSHI 1\nADD\nRET\n","Int"));
            rejects(program("PUSHU\nPUSHU\nRET\n"));
            rejects(program("RET\n"));
        });
        test("CFG join stack mismatch and fallthrough", []{
            rejects(program("PUSHB 0\nJF 4\nPUSHU\nJMP 4\nPUSHU\nRET\n"));
            rejects(program("PUSHB 0\nJF 0\nPUSHU\n"));
            rejects(program("PUSHU\n"));
        });
        test("malformed unreachable instructions rejected", []{
            rejects(program("PUSHU\nRET\nBADOP\n"));
            rejects(program("PUSHU\nRET\nJMP 999\n"));
            rejects(program("PUSHU\nRET\nCALL evil 0\n"));
        });
        test("limits for crafted file, signature, stack and list", []{
            rejects(std::string(4*1024*1024+1,'x'));
            rejects(program("PUSHU\nRET\n","Unit",4097));
            rejects(program("LIST 100001\nRET\n"));
            std::string many;
            for (int i=0;i<4097;++i) many+="PUSHU\n";
            rejects(program(many+"RET\n"));
        });
        test("v0.8 opaque sorted and codec native signatures",[]{
            accepts(program("LIST 0\nCALL sortedInts 1\nRET\n","SortedInts"));
            accepts(program("PUSHS -\nCALL utf8Encode 1\nPUSHI 3\nCALL zstdCompress 2\nRET\n","Bytes"));
            // VBC2 backwards compatibility: a pre-v0.8 user function keeps precedence.
            accepts("VANTA-BC 2\nFUNC main 0 0 Unit\nPUSHU\nRET\nEND\n"
                    "FUNC zstdCompress 2 2 Bytes Bytes Int\nLOAD 0\nRET\nEND\nDONE\n");
        });
        test("static type and definite assignment checks", []{
            rejects(program("LOAD 0\nRET\n","Int",1));
            rejects(program("PUSHI 1\nJF 2\nPUSHU\nRET\n"));
            rejects(program("PUSHI 1\nPUSHB 0\nADD\nRET\n","Int"));
            rejects(program("PUSHI 1\nRET\n","Bool"));
            rejects(program("PUSHB 0\nLIST 1\nCALL sortInts 1\nRET\n","List[Int]"));
            rejects(program("PUSHS -\nUNTRUST\nLIST 1\nPRINT\nRET\n"));
            rejects(program("PUSHB 0\nJF 4\nPUSHI 1\nSTORE 0\nLOAD 0\nRET\n","Int",1));
            // Join admits both sorts; numeric operation must be safe on both.
            rejects(program("PUSHB 0\nJF 4\nPUSHI 1\nJMP 5\nPUSHB 1\nPUSHI 2\nADD\nRET\n","Int"));
            accepts(program("PUSHB 0\nJF 4\nPUSHI 1\nJMP 5\nPUSHF 1.0\nPUSHI 2\nDIV\nRET\n","Float"));
            accepts(program("LIST 0\nLIST 1\nRET\n","List[List[Int]]"));
            // A v0.8 compact native name may instead refer to a user function.
            accepts("VANTA-BC 2\nFUNC zstdCompress 1 1 Bool Int\nPUSHB 1\nRET\nEND\n"
                    "FUNC main 0 0 Unit\nPUSHI 7\nCALL zstdCompress 1\nPRINT\nRET\nEND\nDONE\n");
        });
        test("bounded LISTFLAT chunk construction", []{
            accepts(program("PUSHI 1\nLIST 1\nLIST 0\nPUSHI 2\nLIST 1\nLISTFLAT 3\nRET\n","List[Int]"));
            rejects(program("PUSHI 1\nLISTFLAT 1\nRET\n","List[Int]"));
            rejects(program("LISTFLAT 0\nRET\n","List[Int]"));
            rejects(program("LIST 0\nLISTFLAT 2\nRET\n","List[Int]"));
            rejects(program("PUSHI 1\nLIST 1\nPUSHB 1\nLIST 1\nLISTFLAT 2\nRET\n","List[Int]"));
        });
        test("direct Program verification", []{
            auto p=parse(program("PUSHU\nRET\n"));
            p.functions.at("main").code[1].op="NOT";
            bool failed=false; try {vvm::verify(p);} catch(const vvm::Error&){failed=true;}
            require(failed);
        });
        std::cout<<"Verified "<<passed<<" verifier test groups\n";
        return 0;
    } catch (...) { return 1; }
}
