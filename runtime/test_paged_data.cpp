#include "paged_data.hpp"
#include <atomic>
#include <iostream>
#include <random>
#include <thread>
using namespace vd;
static unsigned checks=0;
void check(bool ok,const char* what){if(!ok)throw std::runtime_error(what);++checks;}
template<class F> void rejects(F&& f,const char* what){
    try{f();}catch(const Error&){++checks;return;}throw std::runtime_error(what);
}
int main(){
    try{
        const std::vector<I> boundaries={-128, -32768, -2147483648LL, std::numeric_limits<I>::min()};
        const std::vector<I> tops={127,32767,2147483647,std::numeric_limits<I>::max()};
        for(std::size_t w=0;w<4;++w){
            std::vector<I> xs(12003);
            for(std::size_t i=0;i<xs.size();++i)xs[i]=(i%2)?boundaries[w]:tops[w];
            auto p=pack(xs);auto source=std::weak_ptr<const std::vector<Octet>>(p.payload.owner);
            PagedPacked pages(p,4096,8192);
            p=pack({});
            check(source.expired(),"original wire frame must not be retained");
            check(pages.width()==(1u<<w)&&pages.count()==xs.size(),"page dimensions");
            check(pages.compressed_pages()==pages.page_count(),"repeated data must compress");
            check(pages.stored_capacity_bytes()<pages.raw_payload_bytes(),"actual page capacity reduction");
            check(pages.at(0)==xs.front()&&pages.at(xs.size()-1)==xs.back(),"page boundaries");
            for(std::size_t pos=4096/pages.width();pos<xs.size();pos+=4096/pages.width())
                check(pages.at(pos)==xs[pos]&&pages.at(pos-1)==xs[pos-1],"cross-page index");
            check(pages.cached_payload_bytes()<=8192,"LRU byte cap");
            std::vector<I> read;pages.for_each([&](I x){read.push_back(x);});
            check(read==xs,"sequential page traversal");
            auto copy=pages;copy.clear_cache();
            check(pages.cached_payload_bytes()==0&&copy.at(0)==xs[0],"shared cache");
            check(pages.cached_payload_bytes()>0,"shared cache accounting");
            rejects([&]{pages.at(-1);},"negative index");
            rejects([&]{pages.at(xs.size());},"out-of-bounds index");
            std::atomic<bool> okay{true};
            std::vector<std::thread> threads;
            for(int t=0;t<4;++t)threads.emplace_back([&,t]{
                try{
                    for(unsigned j=0;j<300;++j){
                        auto i=(j*751u+t*17u)%xs.size();
                        if(pages.at(i)!=xs[i]||pages.cached_payload_bytes()>8192)okay=false;
                        if(j%61==0)pages.clear_cache();
                    }
                }catch(...){okay=false;}
            });
            for(auto& t:threads)t.join();
            check(okay,"concurrent page reads and cache eviction");
        }
        std::mt19937 rng(1187);
        std::vector<I> randoms(16384);
        for(auto& v:randoms)v=static_cast<I>(rng()%256)-128;
        PagedPacked raw(pack(randoms),4096,4096);
        check(raw.compressed_pages()==0&&raw.stored_payload_bytes()==randoms.size(),"incompressible raw fallback");
        check(raw.at(8321)==randoms[8321]&&raw.cached_payload_bytes()==0,"raw page needs no hot cache");
        std::vector<I> mixed(8192,1);
        std::copy_n(randoms.begin(),4096,mixed.begin()+4096);
        PagedPacked hybrid(pack(mixed),4096,0);
        check(hybrid.compressed_pages()==1&&hybrid.page_count()==2,"mixed raw and gzip");
        check(hybrid.at(0)==1&&hybrid.at(4096)==mixed[4096]&&hybrid.cached_payload_bytes()==0,"zero cache");
        PagedPacked tiny(pack(mixed),4096,32);
        check(tiny.at(0)==1&&tiny.cached_payload_bytes()==0,"page larger than cache");
        PagedPacked empty(pack({}));
        unsigned visits=0;empty.for_each([&](I){++visits;});
        check(empty.count()==0&&empty.page_count()==0&&visits==0,"empty page traversal");
        rejects([&]{empty.at(0);},"empty index");
        rejects([&]{PagedPacked p(pack({1}),4095);},"invalid page size");
        rejects([&]{PagedPacked p(pack({1}),4096,MaxBytes+1);},"invalid cache cap");
        rejects([&]{PagedPacked p(pack({1}),4096,4096,10);},"invalid gzip level");
        Packed invalid=pack({1});invalid.width=3;
        rejects([&]{PagedPacked p(invalid);},"invalid packed width");
        invalid=pack({1});invalid.payload.offset=invalid.payload.owner->size()+1;
        rejects([&]{PagedPacked p(invalid);},"invalid packed byte view");

        // Incremental gzip: output identical to original; arbitrary chunk
        // boundaries, exact output cap, empty stream, limits and malformed.
        auto bytes=serialize(pack(randoms));
        std::vector<Octet> zipped,plain;
        auto zip_sink=[&](const Octet* p,std::size_t n){zipped.insert(zipped.end(),p,p+n);};
        GzipStream enc(false,zip_sink,bytes.size,MaxBytes,3);
        for(std::size_t i=0;i<bytes.size;i+=137)enc.push(bytes.slice(i,std::min<std::size_t>(137,bytes.size-i)));
        enc.finish();
        check(enc.input_bytes()==bytes.size&&enc.output_bytes()==zipped.size(),"stream encoder accounting");
        const Bytes z(zipped);
        auto eager=gunzip(z,bytes.size);
        check(eager.size==bytes.size&&std::equal(eager.data(),eager.data()+eager.size,bytes.data()),"stream interoperable encoding");
        auto plain_sink=[&](const Octet* p,std::size_t n){plain.insert(plain.end(),p,p+n);};
        GzipStream dec(true,plain_sink,z.size,bytes.size);
        for(std::size_t i=0;i<z.size;++i)dec.push(z.slice(i,1));
        dec.finish();
        check(plain.size()==bytes.size&&std::equal(plain.begin(),plain.end(),bytes.data()),"bytewise stream decode");
        check(dec.input_bytes()==z.size&&dec.output_bytes()==plain.size(),"decoder accounting");
        auto noop=[](const Octet*,std::size_t){};
        rejects([&]{dec.push(z);},"finished stream");
        rejects([&]{GzipStream d(true,noop,z.size,bytes.size-1);d.push(z);d.finish();},"stream expansion cap");
        rejects([&]{GzipStream d(true,noop,z.size-1,bytes.size);d.push(z);},"stream input cap");
        rejects([&]{GzipStream d(true,noop,z.size,bytes.size);d.push(z.slice(0,z.size-1));d.finish();},"truncated stream");
        rejects([&]{GzipStream d(true,noop,MaxBytes,bytes.size);d.push(z);d.push(Bytes({0}));},"trailing stream chunks");
        auto trailing=zipped;trailing.push_back(0);
        rejects([&]{GzipStream d(true,noop,MaxBytes,bytes.size);d.push(Bytes(trailing));},"trailing stream data");
        auto corrupt=zipped;corrupt[corrupt.size()-8]^=1;
        rejects([&]{GzipStream d(true,noop,MaxBytes,bytes.size);d.push(Bytes(corrupt));d.finish();},"stream crc");
        auto concat=zipped;concat.insert(concat.end(),zipped.begin(),zipped.end());
        rejects([&]{GzipStream d(true,noop,MaxBytes,MaxBytes);d.push(Bytes(concat));d.finish();},"concatenated gzip");
        rejects([&]{GzipStream c(false,noop,bytes.size,1);c.push(bytes);c.finish();},"compressed output cap");
        rejects([&]{GzipStream c(false,noop,bytes.size-1,MaxBytes);c.push(bytes);},"compressed input cap");
        std::vector<Octet> empty_zip;
        GzipStream empty_enc(false,[&](auto p,auto n){empty_zip.insert(empty_zip.end(),p,p+n);},0,100);
        empty_enc.push(Bytes());empty_enc.finish();
        GzipStream empty_dec(true,noop,empty_zip.size(),0);empty_dec.push(Bytes(empty_zip));empty_dec.finish();
        check(empty_dec.output_bytes()==0,"empty exact-cap stream");
        GzipStream failed(false,[](const Octet*,std::size_t){throw Error("sink failure");},MaxBytes,2000);
        rejects([&]{failed.push(bytes);failed.finish();},"sink failure");
        rejects([&]{failed.finish();},"failed stream poisoned");
        std::cout<<"paged data and gzip stream: "<<checks<<" checks passed\n";
    }catch(const std::exception&e){std::cerr<<"paged test failed: "<<e.what()<<"\n";return 1;}
}
