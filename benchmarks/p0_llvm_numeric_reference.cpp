// Independent checked C++ baseline for examples/p0_llvm_numeric.vanta.
// No VM fuel, frame/stack accounting or sandbox. Do not claim equivalent
// runtime security from comparison with these two loops.
#include <cmath>
#include <cstdint>
#include "numeric.hpp"

extern "C" int callSum(std::int64_t n, std::int64_t* out) {
    std::int64_t total=0,i=0;
    while(i<n) {
        std::int64_t x;
        if(__builtin_mul_overflow(i,std::int64_t{3},&x) ||
           __builtin_add_overflow(x,std::int64_t{7},&x))return 1;
        x%=257; // i is nonnegative, x is checked positive.
        if(__builtin_add_overflow(total,x,&total) ||
           __builtin_add_overflow(i,std::int64_t{1},&i))return 1;
    }
    *out=total;
    return 0;
}
extern "C" int floatFold(std::int64_t n,double* out) {
    double total=0.0;
    std::int64_t i=0;
    while(i<n) {
        double x=total+vn::int_div(i,3);
        if(!std::isfinite(x))return 1;
        total=x*0.25;
        if(!std::isfinite(total) || __builtin_add_overflow(i,std::int64_t{1},&i))return 1;
    }
    *out=total;
    return 0;
}
