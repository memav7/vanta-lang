#include "memory.hpp"
#include <cassert>
#include <cstdint>
#include <iostream>
#include <limits>
#include <vector>
#include <string>

template<class F> void fails(F f) {
    bool caught=false;
    try { f(); } catch(const std::bad_alloc&) { caught=true; }
    assert(caught);
}
int main() {
    vam::ScratchArena a(8192);
    assert(a.used()==0 && a.capacity()==8192);
    std::size_t top=0;
    {
        vam::ScratchScope scope(a);
        std::pmr::vector<std::uint8_t> x(&a);
        x.resize(3, 0xA5);
        std::pmr::vector<std::uint64_t> y(&a);
        y.resize(64, UINT64_C(0xFFEEDDCCBBAA9988));
        assert(reinterpret_cast<std::uintptr_t>(y.data()) % alignof(std::uint64_t)==0);
        assert(x[2]==0xA5 && y.back()==UINT64_C(0xFFEEDDCCBBAA9988));
        top=a.used();
        {
            vam::ScratchScope nested(a);
            std::pmr::vector<std::pmr::string> records(&a);
            records.reserve(10);
            for(int i=0;i<10;++i) records.emplace_back(100,'z');
            assert(records[0].get_allocator().resource()==&a);
            assert(records[9][99]=='z');
            const auto high=a.used();
            assert(high>top);
            fails([&]{(void)a.allocate(a.capacity());});
            assert(a.used()==high);
        }
        assert(a.used()==top);
        assert(x[0]==0xA5 && y[0]==UINT64_C(0xFFEEDDCCBBAA9988));
        try {
            vam::ScratchScope nested(a);
            std::pmr::vector<int> tmp(70,9,&a);
            throw std::runtime_error("test");
        } catch(const std::runtime_error&) {}
        assert(a.used()==top);
    }
    assert(a.used()==0 && a.peak_used()>top && a.allocations()>2);
    auto p1=a.allocate(1,1);
    a.reset();
    auto p2=a.allocate(1,1);
    assert(p1==p2);
    a.reset();
    volatile std::size_t impossible=std::numeric_limits<std::size_t>::max();
    fails([&]{(void)a.allocate(impossible);});
    fails([&]{(void)a.allocate(1, alignof(std::max_align_t)*2);});
    fails([]{vam::ScratchArena no(0);});
    fails([]{vam::ScratchArena no(vam::ScratchArena::max_capacity+1);});
    assert(a.used()==0);
    {
        vam::ScratchArena b(17);
        (void)b.allocate(1,1);
        (void)b.allocate(8,8);
        assert(b.used()<=17);
        fails([&]{(void)b.allocate(8,8);});
    }
    assert(a.is_equal(a));
    vam::ScratchArena b(128);
    assert(!a.is_equal(b));
    std::cout<<"scratch arena tests passed (alignment, bounds, nesting, exception rollback, allocator propagation)\n";
}
