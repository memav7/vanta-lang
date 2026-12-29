#pragma once
// Native v0.5 immutable, independently compressed packed pages and bounded
// incremental gzip. Public C++ API; not an allocator or cryptographic codec.
#include "data.hpp"
#include <functional>
#include <list>
#include <mutex>
#include <array>
#include <condition_variable>
#include <limits>
#include <unordered_map>

namespace vd {

inline void validateByteView(const Bytes& bytes) {
    need(bytes.owner && bytes.offset<=bytes.owner->size() &&
         bytes.size<=bytes.owner->size()-bytes.offset,
         "invalid immutable byte view");
}

// Stream callbacks consume a borrowed chunk synchronously; the pointer expires
// on return. Sink code must not throw or recursively use a stream if it expects
// to resume processing. Neither compressor nor decoder is thread-safe.
using ByteSink=std::function<void(const Octet*,std::size_t)>;

class GzipStream {
    ZGuard guard_;
    ByteSink sink_;
    const bool input_is_gzip_;
    const std::size_t max_input_, max_output_;
    std::size_t input_=0, output_=0;
    bool usable_=true, finished_=false, member_ended_=false;

    void emit(const Octet* ptr,std::size_t size) {
        need(size<=max_output_-output_,"gzip stream output limit");
        output_+=size;
        if(size)sink_(ptr,size);
    }
public:
    // Decoder callbacks may run BEFORE the gzip CRC/footer is checked. Stage
    // side effects until finish succeeds; gzip CRC is not authentication.
    explicit GzipStream(bool decode,ByteSink sink,std::size_t max_input,
                        std::size_t max_output,int level=3)
        :guard_(decode),sink_(std::move(sink)),input_is_gzip_(decode),
         max_input_(max_input),max_output_(max_output) {
        need(bool(sink_)&&max_input<=MaxBytes&&max_output<=MaxBytes,
             "gzip stream policy limit");
        need(level>=0&&level<=9,"gzip level");
        auto status=decode?inflateInit2(&guard_.z,31):
            deflateInit2(&guard_.z,level,Z_DEFLATED,31,8,Z_DEFAULT_STRATEGY);
        need(status==Z_OK,"gzip stream initialization failed");
        guard_.ready=true;
    }
    GzipStream(const GzipStream&)=delete;
    GzipStream& operator=(const GzipStream&)=delete;
    GzipStream(GzipStream&&)=delete;
    GzipStream& operator=(GzipStream&&)=delete;

    std::size_t input_bytes()const noexcept {return input_;}
    std::size_t output_bytes()const noexcept {return output_;}

    void push(const Bytes& chunk) {
        need(usable_&&!finished_,"gzip stream not writable");
        usable_=false; // permanently poison the stream on an error
        validateByteView(chunk);
        need(chunk.size<=max_input_-input_,"gzip stream input limit");
        need(!member_ended_||!chunk.size,"unexpected trailing gzip data");
        input_+=chunk.size;
        if(!chunk.size){usable_=true;return;}
        auto& z=guard_.z;
        z.next_in=const_cast<Bytef*>(reinterpret_cast<const Bytef*>(chunk.data()));
        z.avail_in=static_cast<uInt>(chunk.size);
        std::vector<Octet> block(65536);
        for(;;){
            auto old=z.avail_in;
            // Decode at most one byte past the policy cap to detect expansion,
            // including on exact-limit streams needing only trailer processing.
            auto room=std::min(block.size(),max_output_-output_+1);
            z.next_out=block.data();z.avail_out=static_cast<uInt>(room);
            auto status=input_is_gzip_?inflate(&z,Z_NO_FLUSH):deflate(&z,Z_NO_FLUSH);
            auto used=room-z.avail_out;
            if(input_is_gzip_&&status==Z_STREAM_END){
                need(!z.avail_in,"unexpected trailing gzip data");
                emit(block.data(),used);member_ended_=true;break;
            }
            need(status==Z_OK||status==Z_BUF_ERROR,"invalid gzip stream");
            emit(block.data(),used);
            if(!z.avail_in&&z.avail_out)break;
            need(used||z.avail_in!=old,"gzip stream made no progress");
        }
        usable_=true;
    }
    void finish() {
        need(usable_&&!finished_,"gzip stream cannot finish");
        usable_=false;
        if(input_is_gzip_) {
            need(member_ended_,"truncated gzip stream");
        }else{
            auto& z=guard_.z;z.next_in=nullptr;z.avail_in=0;
            std::vector<Octet> block(65536);
            for(;;){
                auto room=std::min(block.size(),max_output_-output_+1);
                z.next_out=block.data();z.avail_out=static_cast<uInt>(room);
                auto status=deflate(&z,Z_FINISH);
                auto used=room-z.avail_out;
                need(status==Z_OK||status==Z_STREAM_END,"gzip stream finish failed");
                emit(block.data(),used);
                if(status==Z_STREAM_END)break;
                need(used!=0,"gzip stream made no progress");
            }
        }
        finished_=true;usable_=true;
    }
};

class PagedPacked {
    struct Page {
        Bytes stored;
        std::size_t raw_size;
        bool compressed;
    };
    struct CacheEntry {
        Bytes data;
        std::list<std::size_t>::iterator position;
    };
    struct State {
        const std::size_t count,width,page_bytes,cache_budget;
        std::vector<Page> pages;
        std::size_t stored_payload=0,stored_capacity=0,compressed_count=0;
        mutable std::mutex lock;
        mutable std::condition_variable available;
        static constexpr auto idle=std::numeric_limits<std::size_t>::max();
        // One inflation per page, at most four concurrent misses per state.
        mutable std::array<std::size_t,4> inflight{{idle,idle,idle,idle}};
        mutable std::uint64_t epoch=0;
        mutable std::list<std::size_t> lru;
        mutable std::unordered_map<std::size_t,CacheEntry> cache;
        mutable std::size_t cached=0;
        State(std::size_t c,std::size_t w,std::size_t pg,std::size_t budget)
            :count(c),width(w),page_bytes(pg),cache_budget(budget){}
    };
    // Private state shared by copies. Page contents are never mutated; cache
    // residency may change. No views into the original full packed frame survive.
    std::shared_ptr<const State> state_;
    static std::shared_ptr<const State> build(const Packed& p,std::size_t page_bytes,
                                               std::size_t cache_bytes,int level) {
        need((p.width==1||p.width==2||p.width==4||p.width==8)&&p.count<=MaxCount,
             "invalid packed page source");
        validateByteView(p.payload);
        need(p.payload.size==p.count*p.width,"packed page source length mismatch");
        need(page_bytes>=4096&&page_bytes<=1024*1024&&page_bytes%p.width==0,
             "invalid packed page size");
        need(cache_bytes<=MaxBytes,"invalid packed cache budget");
        need(level>=0&&level<=9,"gzip page level");
        auto s=std::make_shared<State>(p.count,p.width,page_bytes,cache_bytes);
        s->pages.reserve((p.payload.size+page_bytes-1)/page_bytes);
        for(std::size_t offset=0;offset<p.payload.size;offset+=page_bytes){
            auto n=std::min(page_bytes,p.payload.size-offset);
            auto slice=p.payload.slice(offset,n);
            auto zipped=gzip(slice,level);
            // Compare actual vector capacity, not just logical length: a
            // gzip vector may have reserved more than its content.
            bool use_zip=zipped.owner->capacity()<n;
            Bytes retained=use_zip?std::move(zipped):
                Bytes(std::vector<Octet>(slice.data(),slice.data()+slice.size));
            s->stored_payload+=retained.size;
            s->stored_capacity+=retained.owner->capacity();
            s->compressed_count+=use_zip?1:0;
            s->pages.push_back({std::move(retained),n,use_zip});
        }
        return s;
    }
    Bytes read_page(std::size_t i)const {
        const auto& page=state_->pages[i];
        if(!page.compressed)return page.stored;
        auto& s=*state_;
        std::unique_lock<std::mutex> guard(s.lock);
        std::size_t slot=0;std::uint64_t epoch=0;
        for(;;){
            auto found=s.cache.find(i);
            if(found!=s.cache.end()){
                s.lru.splice(s.lru.begin(),s.lru,found->second.position);
                return found->second.data;
            }
            auto free=std::find(s.inflight.begin(),s.inflight.end(),State::idle);
            if(free!=s.inflight.end() &&
               std::find(s.inflight.begin(),s.inflight.end(),i)==s.inflight.end()){
                slot=static_cast<std::size_t>(free-s.inflight.begin());
                s.inflight[slot]=i;epoch=s.epoch;break;
            }
            s.available.wait(guard);
        }
        guard.unlock();
        try{
            auto raw=gunzip(page.stored,static_cast<I>(page.raw_size));
            need(raw.size==page.raw_size,"packed page expansion mismatch");
            auto capacity=raw.owner->capacity();
            guard.lock();
            // Clear-cache invalidates pending insertions, not their returned
            // immutable page. Cache hits never wait for unrelated inflation.
            if(epoch==s.epoch&&capacity<=s.cache_budget){
                while(capacity>s.cache_budget-s.cached){
                    auto victim=s.cache.find(s.lru.back());
                    s.cached-=victim->second.data.owner->capacity();
                    s.cache.erase(victim);s.lru.pop_back();
                }
                s.lru.push_front(i);
                try{s.cache.emplace(i,CacheEntry{raw,s.lru.begin()});}
                catch(...){s.lru.pop_front();throw;}
                s.cached+=capacity;
            }
            s.inflight[slot]=State::idle;
            guard.unlock();s.available.notify_all();
            return raw;
        }catch(...){
            if(!guard.owns_lock())guard.lock();
            s.inflight[slot]=State::idle;
            guard.unlock();s.available.notify_all();throw;
        }
    }
    template<unsigned W>
    static I value(const Octet* ptr){
        std::uint64_t u=0;
        for(unsigned j=0;j<W;++j)u|=std::uint64_t(ptr[j])<<(8*j);
        constexpr auto sign=std::uint64_t(1)<<(8*W-1);
        constexpr auto mask=[]{
            if constexpr(W==8)return ~std::uint64_t(0);
            else return (std::uint64_t(1)<<(8*W))-1;
        }();
        return u&sign ? -1-static_cast<I>((~u)&mask):static_cast<I>(u);
    }
    template<unsigned W,class F>
    static void visit_page(const Bytes& page,F& callback){
        auto ptr=page.data();
        for(std::size_t offset=0;offset<page.size;offset+=W)
            callback(value<W>(ptr+offset));
    }
public:
    explicit PagedPacked(const Packed& p,std::size_t page_bytes=65536,
                         std::size_t cache_bytes=262144,int level=3)
        :state_(build(p,page_bytes,cache_bytes,level)){}
    // Copy immutable data and the shared hot cache, avoiding deep copies.
    // Copy handles on move too, to keep both instances valid.
    PagedPacked(const PagedPacked&)=default;
    PagedPacked& operator=(const PagedPacked&)=default;
    PagedPacked(PagedPacked&& other)noexcept:state_(other.state_){}
    PagedPacked& operator=(PagedPacked&& other)noexcept {state_=other.state_;return *this;}

    std::size_t count()const noexcept{return state_->count;}
    std::size_t width()const noexcept{return state_->width;}
    std::size_t page_bytes()const noexcept{return state_->page_bytes;}
    std::size_t page_count()const noexcept{return state_->pages.size();}
    std::size_t raw_payload_bytes()const noexcept{return count()*width();}
    std::size_t stored_payload_bytes()const noexcept{return state_->stored_payload;}
    // Excludes owner/page/cache metadata and allocator overhead.
    std::size_t stored_capacity_bytes()const noexcept{return state_->stored_capacity;}
    std::size_t compressed_pages()const noexcept{return state_->compressed_count;}
    std::size_t cached_payload_bytes()const {
        std::lock_guard<std::mutex> guard(state_->lock);
        return state_->cached; // counts allocated payload capacity, not logical size
    }
    void clear_cache()const{
        std::lock_guard<std::mutex> guard(state_->lock);
        state_->cache.clear();state_->lru.clear();state_->cached=0;++state_->epoch;
    }
    I at(I index)const {
        need(index>=0&&static_cast<std::uint64_t>(index)<count(),"packed page index out of bounds");
        auto offset=static_cast<std::size_t>(index)*width();
        auto page=read_page(offset/state_->page_bytes);
        auto ptr=page.data()+offset%state_->page_bytes;
        switch(width()){
            case 1:return value<1>(ptr);case 2:return value<2>(ptr);
            case 4:return value<4>(ptr);default:return value<8>(ptr);
        }
    }
    template<class F>void for_each(F&& callback)const {
        // No lock held while user callback runs. Reads one page at a time,
        // not one decompression per element.
        for(std::size_t i=0;i<page_count();++i){
            auto page=read_page(i);
            switch(width()){
                case 1:visit_page<1>(page,callback);break;
                case 2:visit_page<2>(page,callback);break;
                case 4:visit_page<4>(page,callback);break;
                default:visit_page<8>(page,callback);break;
            }
        }
    }
};
}
