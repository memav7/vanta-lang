#include "float_text.hpp"
#include <cmath>
#include <limits>
#include <iostream>
int main(){
 double value=0;
 if(!vvm::float_parse("5e-324",value)||value!=std::numeric_limits<double>::denorm_min())return 1;
 if(!vvm::float_parse("-5e-324",value)||value!=-std::numeric_limits<double>::denorm_min())return 2;
 if(!vvm::float_parse("0e-999",value)||value!=0)return 3;
 if(vvm::float_parse("1e-999",value)||vvm::float_parse("1e309",value)||vvm::float_parse("1,5",value)||vvm::float_parse("nan",value))return 4;
 if(vvm::float_text(std::numeric_limits<double>::denorm_min())!="5e-324")return 5;
 if(!vvm::float_parse("-0.0",value)||!std::signbit(value))return 6;
 std::cout<<"Portable binary64 subnormal, signed zero and range checks passed\n";
}
