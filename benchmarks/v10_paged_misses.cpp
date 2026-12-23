#include "paged_data.hpp"
#include <algorithm>
#include <array>
#include <chrono>
#include <iostream>
#include <random>
#include <thread>
#include <vector>
// Compressed pages, no LRU residency: concurrent cold misses.
int main(){
 std::vector<vd::I> xs(1'000'000);
 for(size_t i=0;i<xs.size();++i)xs[i]=static_cast<vd::I>(i%97);
 auto p=vd::pack(xs);vd::PagedPacked pages(p,65536,0,3);
 std::vector<double> times;std::int64_t checksum=0;
 for(int round=-2;round<11;++round){
  auto start=std::chrono::steady_clock::now();std::array<vd::I,4> totals{};
  std::vector<std::thread> workers;
  for(size_t j=0;j<4;++j)workers.emplace_back([&,j]{
   for(size_t k=0;k<100;++k){auto idx=(j*65536+(k%3)*4*65536+31)%xs.size();totals[j]+=pages.at(idx);}
  });
  for(auto& t:workers)t.join();
  checksum=0;for(auto t:totals)checksum+=t;
  if(round>=0)times.push_back(std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count());
 }
 std::sort(times.begin(),times.end());
 std::cout<<"threads=4 reads=400 compressed_pages="<<pages.compressed_pages()<<" median_ms="<<times[times.size()/2]<<" checksum="<<checksum<<"\n";
}
