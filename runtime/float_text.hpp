#pragma once
// Locale-independent finite binary64 textual ABI, shared by VM and AOT.
#include <charconv>
#include <cerrno>
#include <cstdlib>
#include <locale.h>
#include <cmath>
#include <iomanip>
#include <locale>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <system_error>

namespace vvm {
inline bool float_parse(std::string_view s,double& value) {
    // Strict decimal syntax; prohibit plus prefix, hex, inf, nan, space,
    // trailing junk. Retain the old from_chars range policy.
    if(s.empty()||s.size()>64)return false;
    std::size_t i=0;
    if(s[i]=='-')++i;
    bool digits=false;[[maybe_unused]] bool nonzero=false;
    auto digit=[&]() {
        if(i==s.size()||s[i]<'0'||s[i]>'9')return false;
        digits=true;nonzero|=s[i]!='0';++i;return true;
    };
    while(digit()){}
    if(i<s.size()&&s[i]=='.'){++i;while(digit()){}}
    if(!digits)return false;
    if(i<s.size()&&(s[i]=='e'||s[i]=='E')){
        ++i;if(i<s.size()&&(s[i]=='+'||s[i]=='-'))++i;
        auto start=i;while(i<s.size()&&s[i]>='0'&&s[i]<='9')++i;
        if(i==start)return false;
    }
    if(i!=s.size())return false;
#if defined(__APPLE__) || defined(VANTA_PORTABLE_FLOAT)
    // Earlier libc++ versions don't provide floating-point charconv.
    // strtod_l is explicitly bound to the C numeric locale (no process-wide
    // setlocale). Apple streams reject representable subnormals as failbit.
    struct NumericLocale {
        locale_t loc=newlocale(LC_NUMERIC_MASK,"C",nullptr);
        ~NumericLocale(){if(loc)freelocale(loc);}
    };
    static const NumericLocale numeric;
    if(!numeric.loc)return false;
    const std::string input(s); char* end=nullptr;
    const int saved_errno=errno; errno=0;
    value=strtod_l(input.c_str(),&end,numeric.loc);
    const int parse_errno=errno; errno=saved_errno;
    if(end!=input.c_str()+input.size() || (parse_errno && parse_errno!=ERANGE))return false;
    // ERANGE with a finite nonzero subnormal is valid. Reject overflow and
    // nonzero decimal values rounded all the way to zero.
    if(nonzero&&value==0)return false;
#else
    auto r=std::from_chars(s.data(),s.data()+s.size(),value,std::chars_format::general);
    if(r.ec!=std::errc{}||r.ptr!=s.data()+s.size())return false;
#endif
    return std::isfinite(value);
}
inline std::string float_text(double value) {
    if(!std::isfinite(value))throw std::runtime_error("non-finite floating-point result");
    std::string s;
#if defined(__APPLE__) || defined(VANTA_PORTABLE_FLOAT)
    // Search for the shortest rounded decimal precision that round-trips.
    // This avoids Apple's missing floating to_chars. Formatting equality
    // on actual Apple libc++ platforms needs CI confirmation.
    for(int n=1;n<=17;++n){
        std::ostringstream out;out.imbue(std::locale::classic());
        out<<std::scientific<<std::setprecision(n-1)<<value;
        s=out.str();
        double parsed=0;
        if(float_parse(s,parsed)&&parsed==value&&(value!=0||std::signbit(parsed)==std::signbit(value)))break;
    }
#else
    char buf[128];
    auto r=std::to_chars(buf,buf+sizeof(buf),value,std::chars_format::scientific);
    if(r.ec!=std::errc{})throw std::runtime_error("float formatting failure");
    s.assign(buf,r.ptr);
#endif
    auto e=s.find('e');
    if(e==std::string::npos || e+2>=s.size())throw std::runtime_error("float formatting failure");
    char sign=s[e+1]; int exp=0;
    auto n=std::from_chars(s.data()+e+2,s.data()+s.size(),exp);
    if(n.ec!=std::errc{}||n.ptr!=s.data()+s.size())throw std::runtime_error("float formatting failure");
    if(sign=='-') exp=-exp;
    if(exp < -4 || exp>=16) return s;
    const bool neg=s.front()=='-';
    std::string digits;
    for(std::size_t i=neg?1:0;i<e;++i)if(s[i]!='.')digits+=s[i];
    int point=1+exp;
    std::string out=neg?"-":"";
    if(point<=0){out+="0.";out.append(static_cast<std::size_t>(-point),'0');out+=digits;}
    else if(static_cast<std::size_t>(point)>=digits.size()){
        out+=digits;out.append(static_cast<std::size_t>(point)-digits.size(),'0');out+=".0";
    }else{out+=digits.substr(0,point);out+=".";out+=digits.substr(point);}
    return out;
}
}
