#include "work_pool.hpp"
#include <iostream>
#include <cassert>
#include <atomic>
#if !defined(_WIN32)
#include <csignal>
#include <sys/wait.h>
#include <unistd.h>
// A child forked after the pool has run must still complete work (serially)
// and exit cleanly, including the pool's destructor. Regression for a hang
// found in the AI pre-review: the child inherited the pool without threads.
static void fork_safety(){
    vd::WorkPool pool(4);
    std::vector<int> warm(64);
    pool.run(warm.size(),[&](std::size_t i){warm[i]=1;});
    vd::defaultWorkPool().run(warm.size(),[&](std::size_t i){warm[i]=2;});
    const pid_t child=fork();
    assert(child>=0);
    if(child==0){
        alarm(10);  // A hang becomes SIGALRM instead of a stuck test.
        std::vector<int> output(256);
        pool.run(output.size(),[&](std::size_t i){output[i]=int(i)*2;});
        for(std::size_t i=0;i<output.size();++i)if(output[i]!=int(i)*2)_exit(2);
        if(pool.workers()!=1)_exit(3);
        bool rejected=false;
        try{pool.run(8,[](std::size_t i){if(i==3)throw std::runtime_error("x");});}catch(const std::runtime_error&){rejected=true;}
        if(!rejected)_exit(4);
        // The shared static pool, too; std::exit then runs its destructor in
        // the child, as a real host would.
        std::atomic<unsigned> count{0};
        vd::defaultWorkPool().run(100,[&](std::size_t){++count;});
        if(count!=100)_exit(5);
        std::exit(0);
    }
    int status=0;
    assert(waitpid(child,&status,0)==child);
    if(!(WIFEXITED(status)&&WEXITSTATUS(status)==0))std::cerr<<"child status exited="<<WIFEXITED(status)<<" code="<<WEXITSTATUS(status)<<" signaled="<<WIFSIGNALED(status)<<" sig="<<WTERMSIG(status)<<"\n";
    assert(WIFEXITED(status)&&WEXITSTATUS(status)==0);
    assert(pool.workers()==4);  // The parent's pool is unaffected.
}
#endif
int main(){
#if !defined(_WIN32)
    fork_safety();
#endif
    for(std::size_t workers: {1u,2u,4u,8u}){
        vd::WorkPool pool(workers);
        for(int round=0;round<20;++round){
            std::vector<int> output(256);
            pool.run(output.size(),[&](std::size_t i){output[i]=int(i)+round;});
            for(std::size_t i=0;i<output.size();++i)assert(output[i]==int(i)+round);
        }
        bool rejected=false;
        try{pool.run(64,[](std::size_t i){if(i==7)throw std::runtime_error("test");});}catch(const std::runtime_error&){rejected=true;}
        assert(rejected);
        std::atomic<unsigned> count{0};
        pool.run(100,[&](std::size_t){++count;});assert(count==100);
        try{pool.run(vd::WorkPool::max_blocks+1,[](auto){});assert(false);}catch(const vd::Error&){}
    }
    // Multiple independent callers serialize jobs; no shared result corruption.
    vd::WorkPool pool(4);
    std::atomic<unsigned> count{0};std::vector<std::thread> callers;
    for(int i=0;i<4;++i)callers.emplace_back([&]{for(int j=0;j<20;++j)pool.run(50,[&](auto){++count;});});
    for(auto& t:callers)t.join();
    assert(count==4000);
    std::cout<<"bounded reusable worker pool checks passed\n";
}
