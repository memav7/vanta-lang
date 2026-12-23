#include "data.hpp"
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <vector>

using clock_type = std::chrono::steady_clock;
int main(int argc, char** argv) {
    if (argc != 4) return 2;
    const int width = std::stoi(argv[1]);
    const size_t n = std::stoul(argv[2]);
    const int rounds = std::stoi(argv[3]);
    if (n == 0 || rounds <= 0 || width < 1 || width > 8 || (width & (width - 1))) return 2;
    std::vector<int64_t> xs(n);
    uint32_t state = 7;
    for (size_t i=0;i<n;++i) {
        state = state * 1664525u + 1013904223u;
        if (width == 1) xs[i] = (state & 255u) - 128LL;
        else if (width == 2) xs[i] = (state & 65535u) - 32768LL;
        else if (width == 4) xs[i] = state - 2147483648LL;
        else xs[i] = (state - 2147483648LL) * 4294967296LL + 123;
    }
    xs[0] = width == 8 ? std::numeric_limits<int64_t>::min() : -(1LL << (8 * width - 1));
    for (int r=0;r<rounds;++r) {
        auto a=clock_type::now();
        auto packed = vd::pack(xs);
        auto bytes = vd::serialize(packed);
        auto c=clock_type::now();
        if (bytes.owner != packed.payload.owner) return 4;
        auto unpacked = vd::unpack(vd::deserialize(bytes));
        auto d=clock_type::now();
        if (unpacked != xs) return 3;
        auto ms = [](auto t){return std::chrono::duration<double,std::milli>(t).count();};
        std::cout << ms(c-a) << ' ' << ms(d-c) << ' ' << bytes.size << ' ';
        uint32_t crc=0;
        for (int i=0;i<4;++i) crc |= uint32_t(bytes.at(12+i))<<(8*i);
        std::cout << crc << '\n';
    }
}
