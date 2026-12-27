#include "task_scope.hpp"
#include <iostream>
using namespace vvm;
namespace {
int checks=0;
void require(bool b,const char* msg){if(!b)throw std::runtime_error(msg);++checks;}
HostValue integer(std::int64_t n){HostValue v;v.kind=HostValue::Kind::Int;v.integer=n;return v;}
PreparedProgram program(){
    std::istringstream in("VANTA-BC 3\nFUNC main 0 0 Unit\nPUSHU\nRET\nEND\n"
       "FUNC square 1 1 Int Int\nLOAD 0\nLOAD 0\nMUL\nRET\nEND\n"
       "FUNC spin 0 0 Unit\nJMP 0\nEND\n"
       "FUNC fail 0 0 Unit\nPUSHI 42\nTHROW\nEND\nDONE\n");
    return load_prepared(in);
}
template<class F> void rejected(F call){bool reject=false;try{call();}catch(const Error&){reject=true;}require(reject,"expected rejection");}
}
int main(){
 try {
    auto p=program();Limits budget;budget.timeout_ms=2000;
    {
        TaskScope scope(p,budget,4,2);
        auto a=scope.submit("square",{integer(7)});
        auto b=scope.submit("square",{integer(11)});
        require(scope.await(b).value.integer==121,"await later task");
        require(scope.await(a).value.integer==49,"await first task");
        rejected([&]{scope.await(a);});
        scope.join();rejected([&]{scope.submit("square",{integer(1)});});
    }
    {
        TaskScope scope(p,budget,1,1);
        auto a=scope.submit("square",{integer(9)});
        rejected([&]{scope.submit("square",{integer(1)});});
        require(scope.await(a).value.integer==81,"capacity rejection does not poison task");
        scope.join();
    }
    {
        TaskScope scope(p,budget,2,2);
        auto a=scope.submit("fail",{});
        rejected([&]{scope.await(a);});
        rejected([&]{scope.join();});
    }
    {
        TaskScope scope(p,budget,1,1);
        auto a=scope.submit("spin",{});
        scope.cancel();
        rejected([&]{scope.await(a);});
        rejected([&]{scope.join();});
    }
    {
        Limits short_budget=budget;short_budget.steps=100'000'000;short_budget.timeout_ms=5;
        TaskScope scope(p,short_budget,1,1);
        auto a=scope.submit("spin",{});
        rejected([&]{scope.await(a);});
        rejected([&]{scope.join();});
    }
    {
        TaskScope scope(p,budget,1,1);scope.submit("spin",{});
        // Destructor must cancel and join without leaking a worker.
    }
    {
        Limits tiny=budget;tiny.steps=10;
        TaskScope scope(p,tiny,2,1);
        auto a=scope.submit("square",{integer(2)});
        rejected([&]{scope.await(a);});
    }
    rejected([&]{TaskScope scope(p,budget,33,1);});
    rejected([&]{TaskScope scope(p,budget,8,9);});
    std::cout<<"Native structured task checks passed: "<<checks<<"\n";
    return 0;
 }catch(const std::exception& e){std::cerr<<e.what()<<"\n";return 1;}
}
