#include "compact_text.hpp"
#include <cassert>
#include <iostream>
int main(){
    using va::Text;
    for(std::size_t n=0;n<=Text::inline_capacity+2;++n){
        std::string s(n,'a');Text x(s);assert(x.view()==s);
        assert(x.is_inline()==(n<=Text::inline_capacity));
        Text y=x;assert(y==x);
        if(n>Text::inline_capacity)assert(y.view().data()==x.view().data());
        x=Text("abc",3);assert(y.view()==s);
        Text z(std::move(y));assert(z.view()==s&&y.view()==s);
    }
    Text a("a\0z",3),b("a\0y",3);
    assert(a>b&&b<a&&a!=b&&a.size()==3);
    Text u("Caf\xc3\xa9",5);assert(u.view()=="Caf\xc3\xa9");
    std::cout<<"compact text tests passed; cell bytes="<<sizeof(Text)<<" inline bytes="<<Text::inline_capacity<<" vs std::string="<<sizeof(std::string)<<"\n";
}
