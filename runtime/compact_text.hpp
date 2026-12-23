#pragma once
// Immutable native UTF-8 text storage. Short text inline; long text shares
// a const owner. No mutation or escaping raw pointer in the source language.
#include <array>
#include <cstdint>
#include <cstring>
#include <memory>
#include <string>
#include <string_view>
#include <variant>
#include <utility>
namespace va {
class Text {
    struct Small {
        std::array<char,23> data{};
        std::uint8_t size=0;
    };
    using Long=std::shared_ptr<const std::string>;
    std::variant<Small,Long> content_{Small{}};
    static Small small(std::string_view s){
        Small b;
        if(!s.empty()) std::memcpy(b.data.data(),s.data(),s.size());
        b.size=static_cast<std::uint8_t>(s.size());return b;
    }
public:
    static constexpr std::size_t inline_capacity=23;
    Text()=default;
    explicit Text(std::string s) {
        if(s.size()<=inline_capacity) content_=small(s);
        else content_=std::make_shared<const std::string>(std::move(s));
    }
    Text(const char* p,std::size_t n) {
        if(n<=inline_capacity) content_=small(std::string_view(p,n));
        else content_=std::make_shared<const std::string>(p,n);
    }
    // Keep moved-from objects valid, even if a host explicitly moves a handle.
    Text(const Text&)=default;
    Text& operator=(const Text&)=default;
    Text(Text&& other) noexcept:content_(other.content_){}
    Text& operator=(Text&& other) noexcept {content_=other.content_;return *this;}
    bool is_inline()const noexcept{return content_.index()==0;}
    std::string_view view()const noexcept {
        if(auto b=std::get_if<Small>(&content_))return {b->data.data(),b->size};
        return *std::get<Long>(content_);
    }
    std::size_t size()const noexcept{return view().size();}
    friend bool operator==(const Text&a,const Text&b)noexcept{return a.view()==b.view();}
    friend bool operator!=(const Text&a,const Text&b)noexcept{return !(a==b);}
    friend bool operator<(const Text&a,const Text&b)noexcept{return a.view()<b.view();}
    friend bool operator<=(const Text&a,const Text&b)noexcept{return a.view()<=b.view();}
    friend bool operator>(const Text&a,const Text&b)noexcept{return a.view()>b.view();}
    friend bool operator>=(const Text&a,const Text&b)noexcept{return a.view()>=b.view();}
};
}
