#include "columnar.hpp"
#include <iostream>
#include <limits>
#include <random>

namespace {
unsigned checks=0;
using vd::I;
void check(bool ok,const char* why) {
    if(!ok)throw std::runtime_error(why);
    ++checks;
}
template<class F> void rejects(F f,const char* why) {
    try{f();}catch(const vd::Error&){++checks;return;}
    throw std::runtime_error(why);
}
vd::Bytes wire_of(const vd::ColumnBatch& b) {
    std::vector<vd::Octet> bytes;
    b.writeTo([&](const vd::Octet* c,std::size_t n){bytes.insert(bytes.end(),c,c+n);});
    return vd::Bytes(std::move(bytes));
}
}

int main() {
    try {
        constexpr auto hi=std::numeric_limits<I>::max(),lo=std::numeric_limits<I>::min();
        const auto keys=vd::pack({1,2,3,-1,2}),vals=vd::pack({10,-20,30,40,60});
        check(vd::columnarFilterSum(keys,vals,1,2)==vd::ColumnSum{50,3},"basic filter");
        check(vd::columnarFilterSum(keys,vals,2,2)==vd::ColumnSum{40,2},"exact boundary");
        check(vd::columnarFilterSum(keys,vals,9,10)==vd::ColumnSum{0,0},"none selected");
        check(vd::columnarFilterSum(keys,vals,lo,hi)==vd::ColumnSum{120,5},"all selected");
        check(vd::columnarFilterSum(vd::pack({}),vd::pack({}),0,1)==vd::ColumnSum{},
              "empty columns");
        rejects([&]{vd::columnarFilterSum(keys,vals,3,2);},"invalid range");
        rejects([&]{vd::columnarFilterSum(keys,vd::pack({1}),0,1);},"unequal columns");

        auto wideKeys=vd::pack({hi,lo,0});
        check(vd::columnarFilterSum(wideKeys,vd::pack({10,20,30}),hi,hi)==vd::ColumnSum{10,1},
              "max predicate");
        check(vd::columnarFilterSum(wideKeys,vd::pack({10,20,30}),lo,lo)==vd::ColumnSum{20,1},
              "min predicate");
        check(vd::columnarFilterSum(vd::pack({0,1,0}),vd::pack({hi,hi,-hi}),0,0)==vd::ColumnSum{0,2},
              "skip unselected overflows");
        rejects([&]{vd::columnarFilterSum(vd::pack({0,0,0}),vd::pack({hi,1,-1}),0,0);},
                "selected positive partial overflow");
        rejects([&]{vd::columnarFilterSum(vd::pack({0,0,0}),vd::pack({lo,-1,1}),0,0);},
                "selected negative partial overflow");

        const auto groups=vd::columnarGroupedSum(vd::pack({0,2,0,1}),vd::pack({1,10,3,-2}),4);
        check(groups==std::vector<vd::ColumnSum>{{4,2},{-2,1},{10,1},{0,0}},"dense group sums");
        check(vd::columnarGroupedSum(vd::pack({}),vd::pack({}),1)==
              std::vector<vd::ColumnSum>{{0,0}},"empty groups");
        rejects([&]{vd::columnarGroupedSum(keys,vals,4);},"negative group key");
        rejects([&]{vd::columnarGroupedSum(vd::pack({2}),vd::pack({5}),2);},"group key at cap");
        rejects([&]{vd::columnarGroupedSum(vd::pack({}),vd::pack({}),0);},"zero groups");
        rejects([&]{vd::columnarGroupedSum(vd::pack({}),vd::pack({}),vd::MaxColumnGroups+1);},
                "too many groups");
        rejects([&]{vd::columnarGroupedSum(vd::pack({0,0,0}),vd::pack({hi,1,-1}),1);},
                "group partial overflow");
        check(vd::columnarGroupedSum(vd::pack({0,1,0,1}),vd::pack({hi,hi,-hi,-hi}),2)==
              std::vector<vd::ColumnSum>{{0,2},{0,2}},"independent group accumulation");

        // Deterministic narrow and wide mixed-width signed scans against a
        // plain scalar reference, including non-vector-size tail lengths.
        std::mt19937_64 rng(14987);
        const std::vector<I> limits={127,32767,1000000,2147483649LL};
        for(auto keyLimit:limits)for(auto valLimit:limits)for(auto n:{1,7,31,37,513}) {
            std::vector<I> k(n),v(n);
            k[0]=keyLimit;v[0]=valLimit;
            for(int i=1;i<n;++i) {
                k[i]=static_cast<I>(rng()%static_cast<std::uint64_t>(2*keyLimit+1))-keyLimit;
                v[i]=static_cast<I>(rng()%static_cast<std::uint64_t>(2*valLimit+1))-valLimit;
            }
            vd::ColumnSum expected;
            const I l=-keyLimit/2,h=keyLimit/2;
            for(int i=0;i<n;++i)if(k[i]>=l&&k[i]<=h){expected.sum+=v[i];++expected.count;}
            check(vd::columnarFilterSum(vd::pack(k),vd::pack(v),l,h)==expected,"randomized filter");
        }


        // Large seeded mixed-sign regression: this catches bugs in optimized
        // signed mask/vector reductions missed by tiny unit-test samples.
        {
            std::uint32_t keyState=471723u,valState=19373u;
            std::vector<I> k(vd::MaxCount),v(vd::MaxCount);
            for(std::size_t i=0;i<k.size();++i) {
                keyState=keyState*1664525u+1013904223u;
                valState=valState*1664525u+1013904223u;
                k[i]=static_cast<I>((keyState>>16)%1024);
                v[i]=static_cast<I>(valState%60001)-30000;
            }
            auto pk=vd::pack(k),pv=vd::pack(v);
            check(pk.width==2&&pv.width==2,"seeded int16 widths");
            check(vd::columnarFilterSum(pk,pv,256,767)==vd::ColumnSum{8774467,499909},
                  "large seeded signed masked reduction");
            std::vector<vd::ColumnSum> expected(1024);
            for(std::size_t i=0;i<k.size();++i) {
                expected[static_cast<std::size_t>(k[i])].sum+=v[i];
                ++expected[static_cast<std::size_t>(k[i])].count;
            }
            check(vd::columnarGroupedSum(pk,pv,1024)==expected,"large seeded group aggregation");
        }

        auto bad=keys;bad.payload.owner.reset();
        rejects([&]{vd::columnarFilterSum(bad,vals,0,2);},"null owner");
        bad=keys;bad.payload.offset=std::numeric_limits<std::size_t>::max();
        rejects([&]{vd::columnarFilterSum(bad,vals,0,2);},"malformed offset");
        bad=keys;bad.width=3;
        rejects([&]{vd::columnarGroupedSum(bad,vals,4);},"malformed width");

        const auto batch=vd::ColumnBatch::fromColumns(keys,vals);
        check(batch.rowCount()==keys.count,"row count");
        check(batch.keys().frame.owner==keys.frame.owner&&batch.values().frame.owner==vals.frame.owner,
              "reuse existing column frames");
        unsigned calls=0;
        batch.writeTo([&](const vd::Octet* p,std::size_t n){
            if(calls==0)check(n==vd::ColumnBatch::WireHeader,"header segment");
            if(calls==1)check(p==keys.frame.data()&&n==keys.frame.size,"zero-copy key segment");
            if(calls==2)check(p==vals.frame.data()&&n==vals.frame.size,"zero-copy value segment");
            ++calls;
        });
        check(calls==3,"scatter/gather segments");

        const auto wire=wire_of(batch);
        check(wire.size==batch.wireSize(),"frame length");
        const auto restored=vd::ColumnBatch::fromWire(wire);
        check(restored.keys().frame.owner==wire.owner&&restored.values().frame.owner==wire.owner,
              "decode retains complete wire owner");
        check(vd::unpack(restored.keys())==vd::unpack(keys)&&vd::unpack(restored.values())==vd::unpack(vals),
              "frame roundtrip");
        check(vd::columnarFilterSum(restored.keys(),restored.values(),1,2)==vd::ColumnSum{50,3},
              "filter zero-copy decoded view");
        // VCL1 validates views at arbitrary offsets, not just owner start.
        std::vector<vd::Octet> prefixed{99,98,97};
        prefixed.insert(prefixed.end(),wire.data(),wire.data()+wire.size);
        const auto prefix=vd::Bytes(std::move(prefixed));
        check(vd::ColumnBatch::fromWire(prefix.slice(3,wire.size)).rowCount()==5,
              "nonzero offset frame");
        auto movable=vd::ColumnBatch::fromColumns(keys,vals);
        auto moved=std::move(movable);
        check(moved.rowCount()==5,"moved batch owner");
        rejects([&]{movable.writeTo([](const vd::Octet*,std::size_t){});},
                "moved-from wire cannot be emitted");
        const auto empty=vd::ColumnBatch::fromWire(wire_of(
            vd::ColumnBatch::fromColumns(vd::pack({}),vd::pack({}))));
        check(empty.rowCount()==0,"empty frame");

        rejects([&]{vd::ColumnBatch::fromWire(wire.slice(0,wire.size-1));},"truncated batch");
        auto bytes=*wire.owner;bytes.push_back(0);
        rejects([&]{vd::ColumnBatch::fromWire(vd::Bytes(bytes));},"trailing data");
        bytes=*wire.owner;bytes[0]='Q';
        rejects([&]{vd::ColumnBatch::fromWire(vd::Bytes(bytes));},"bad magic");
        bytes=*wire.owner;bytes[4]=0;
        rejects([&]{vd::ColumnBatch::fromWire(vd::Bytes(bytes));},"bad key length");
        bytes=*wire.owner;bytes.back()^=1;
        rejects([&]{vd::ColumnBatch::fromWire(vd::Bytes(bytes));},"bad value CRC");
        auto malformedWire=wire;malformedWire.owner.reset();
        rejects([&]{vd::ColumnBatch::fromWire(malformedWire);},"invalid wire owner");
        bad=keys;bad.frame=vals.frame;
        rejects([&]{vd::ColumnBatch::fromColumns(bad,vals);},"inconsistent payload/frame owner");
        rejects([&]{vd::ColumnBatch::fromColumns(keys,vd::pack({0}));},"invalid batch row count");
        bad=keys;bad.frame=vd::Bytes{};
        check(vd::unpack(vd::ColumnBatch::fromColumns(bad,vals).keys())==vd::unpack(keys),
              "payload-only frame creation");

        std::cout<<"columnar scan and wire tests passed: "<<checks<<"\n";
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<"columnar tests failed: "<<e.what()<<"\n";
        return 1;
    }
}
