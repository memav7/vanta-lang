#pragma once
// Immutable native value: O(1) aliasing, non-mutating access and snapshot semantics.
// Only the trusted host constructs from a freshly owned vector; no mutable view.
#include <memory>
#include <vector>
#include <cstdint>
#include <initializer_list>
#include <utility>
namespace va {
using I = std::int64_t;
class L {
    using V = std::vector<I>;
    std::shared_ptr<const V> owner_;
public:
    L() noexcept = default;
    L(std::initializer_list<I> xs):owner_(xs.size()==0?nullptr:std::make_shared<const V>(xs)){}
    explicit L(V xs):owner_(xs.empty()?nullptr:std::make_shared<const V>(std::move(xs))){}
    const V& values() const noexcept {
        static const V empty;
        return owner_?*owner_:empty;
    }
    std::size_t size() const noexcept {return values().size();}
    bool empty() const noexcept {return size()==0;}
    auto begin() const noexcept {return values().cbegin();}
    auto end() const noexcept {return values().cend();}
    I operator[](std::size_t i) const noexcept {return values()[i];}
    friend bool operator==(const L&a,const L&b) {return a.owner_==b.owner_ || a.values()==b.values();}
    friend bool operator!=(const L&a,const L&b) {return !(a==b);}
};
}
