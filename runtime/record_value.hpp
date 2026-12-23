#pragma once
// Immutable, bounded heterogeneous storage for compiler-lowered nominal records.
// The source checker owns nominal type identity. The bytecode runtime validates
// the opaque tag, field bounds and individual field variants on every access.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <memory>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <variant>
#include <vector>

namespace vr {
struct Error final : std::runtime_error { using std::runtime_error::runtime_error; };
inline constexpr std::size_t max_fields=32, max_depth=16, max_string_bytes=1'000'000;
struct Node;
using NodePtr=std::shared_ptr<const Node>;
using String=std::shared_ptr<const std::string>;
using Field=std::variant<std::int64_t,bool,double,String,NodePtr>;
struct Node {
    const std::vector<Field> fields;
    const std::size_t depth;
    Node(std::vector<Field> f,std::size_t d):fields(std::move(f)),depth(d){}
};
class Record {
    NodePtr owner_;
    explicit Record(NodePtr owner):owner_(std::move(owner)) {
        if(!owner_)throw Error("invalid record owner");
    }
    Record append(Field value,std::size_t child_depth=0) const {
        auto d=std::max(depth(),child_depth+1);
        if(size()>=max_fields || d>max_depth)throw Error("record bounds exceeded");
        std::vector<Field> fields;
        fields.reserve(size()+1);
        if(owner_)fields.insert(fields.end(),owner_->fields.begin(),owner_->fields.end());
        fields.push_back(std::move(value));
        return Record(std::make_shared<const Node>(std::move(fields),d));
    }
public:
    using String=vr::String;
    Record()=default;
    std::size_t size()const noexcept{return owner_?owner_->fields.size():0;}
    std::size_t depth()const noexcept{return owner_?owner_->depth:1;}
    Record push(std::int64_t x)const{return append(x);}
    Record push(bool x)const{return append(x);}
    Record push(double x)const{
        if(!std::isfinite(x))throw Error("non-finite record field");
        return append(x);
    }
    Record push(String x)const{
        if(!x || x->size()>max_string_bytes)throw Error("record string bounds exceeded");
        return append(std::move(x));
    }
    Record push(const Record& x)const{
        // Preserve an empty record as an explicit immutable child.
        NodePtr child=x.owner_?x.owner_:std::make_shared<const Node>(std::vector<Field>{},1);
        return append(std::move(child),x.depth());
    }
    template<class T> T get(std::int64_t index)const{
        if(index<0 || static_cast<std::uint64_t>(index)>=size())throw Error("record field index out of bounds");
        const auto& v=owner_->fields[static_cast<std::size_t>(index)];
        if constexpr(std::is_same_v<T,Record>){
            if(auto p=std::get_if<NodePtr>(&v))return Record(*p);
        }else{
            if(auto p=std::get_if<T>(&v))return *p;
        }
        throw Error("record field type mismatch");
    }
};
inline const char* collection_error(std::int64_t code)noexcept{
    switch(code){
        case 1:return "map requires key/value pairs";
        case 2:return "map contains duplicate key";
        case 3:return "map entry count limit";
        case 4:return "set contains duplicate value";
        case 5:return "set entry count limit";
        case 6:return "sorted collection keys must be strictly increasing";
        case 7:return "sorted map key/value length mismatch";
        case 8:return "sorted collection entry count limit";
        default:return "invalid collection";
    }
}
}
