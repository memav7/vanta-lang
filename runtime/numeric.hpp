#pragma once
#include <cstdint>
#include <limits>
#include <cmath>
#include <stdexcept>
namespace vn {
// The ratio of two int64s fits a normal double (unless numerator is zero).
// Use exact integer quotient/remainder to round once, ties-to-even.
inline double int_div(std::int64_t a,std::int64_t b){
    if(!b) throw std::runtime_error("division by zero");
    const bool negative=(a<0)!=(b<0);
    auto mag=[](std::int64_t x)->std::uint64_t{return x<0?std::uint64_t(-(x+1))+1:std::uint64_t(x);};
    auto x=mag(a),y=mag(b);
    if(!x)return negative?-0.0:0.0;
#if defined(__SIZEOF_INT128__)
    __extension__ using U=unsigned __int128;
    auto bit=[](std::uint64_t n){int k=0;while(n>>=1)++k;return k;};
    int exp=bit(x)-bit(y);
    if(exp>=0 ? U(x)<(U(y)<<exp) : (U(x)<<(-exp))<U(y))--exp;
    int shift=52-exp;
    U n=x,d=y;
    if(shift>=0)n<<=shift;else d<<=-shift;
    auto q=n/d,r=n%d;
    if(r>d-r || (r==d-r && (q&1)))++q;
    double v=std::ldexp(static_cast<double>(q),exp-52);
    return negative?-v:v;
#else
    // This source is only certified on compilers with unsigned 128-bit support.
    return static_cast<double>(a)/static_cast<double>(b);
#endif
}
inline int cmp(std::int64_t a,double b){
    if(b<-9223372036854775808.0)return 1;
    if(b>=9223372036854775808.0)return -1;
    auto t=static_cast<std::int64_t>(b);
    if(a<t)return -1;
    if(a>t)return 1;
    auto exact=static_cast<double>(t);
    return exact<b?-1:exact>b?1:0;
}
inline int cmp(double a,std::int64_t b){return -cmp(b,a);}
// Floor division matching Vanta's floor-modulo `%`: a == q*b + mod(a,b).
// Caller rejects b==0. Returns false on overflow (int64 min / -1).
inline bool floor_div(std::int64_t a,std::int64_t b,std::int64_t& out){
    if(a==std::numeric_limits<std::int64_t>::min() && b==-1)return false;
    auto q=a/b;
    if((a%b!=0) && ((a<0)!=(b<0)))--q;
    out=q;return true;
}
enum class Round { Trunc, Floor, Ceil, Nearest };
// Float to Int with an explicit rounding mode; Nearest is half away from zero
// (std::round). Returns false for non-finite input or a result outside int64.
inline bool float_to_int(double x,Round mode,std::int64_t& out){
    if(!std::isfinite(x))return false;
    double r=mode==Round::Trunc?std::trunc(x):mode==Round::Floor?std::floor(x):
             mode==Round::Ceil?std::ceil(x):std::round(x);
    if(!(r>=-9223372036854775808.0 && r<9223372036854775808.0))return false;
    out=static_cast<std::int64_t>(r);return true;
}
}
