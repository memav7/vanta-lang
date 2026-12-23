#include "parallel.hpp"
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

namespace {

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

template <typename Fn>
void rejects(Fn fn, const char* message) {
    try { fn(); }
    catch (const vvm::Error& error) {
        require(message == std::string(error.what()), "unexpected rejection diagnostic");
        return;
    }
    throw std::runtime_error("expected VVM error");
}

} // namespace

int main() {
    using vvm::parallel_squares;
    try {
        const std::vector<std::int64_t> input{7, -2, 0, -13, 5, 5, 2, -1, 9, 12, -8};
        const std::vector<std::int64_t> expected{49, 4, 0, 169, 25, 25, 4, 1, 81, 144, 64};
        for (std::size_t worker = 1; worker <= 8; ++worker)
            require(parallel_squares(input, worker) == expected, "ordered or single-thread result");
        require(parallel_squares({-7}, 8) == std::vector<std::int64_t>{49}, "one-item input");
        require(parallel_squares({}, 4).empty(), "empty input");

        std::vector<std::int64_t> large(vvm::max_parallel_items);
        for (std::size_t i = 0; i < large.size(); ++i)
            large[i] = static_cast<std::int64_t>(i) - 50000;
        const auto large_result = parallel_squares(large, 8);
        require(large_result == parallel_squares(large, 1), "large parallel/single agreement");
        for (std::size_t i = 0; i < large.size(); ++i)
            require(large_result[i] == large[i] * large[i], "large expected value");

        require(parallel_squares({vvm::square_i64_limit, -vvm::square_i64_limit}) ==
                    std::vector<std::int64_t>{9223372030926249001LL, 9223372030926249001LL},
                "signed maximum square boundary");

        for (auto value : {vvm::square_i64_limit + 1, -vvm::square_i64_limit - 1,
                           std::numeric_limits<std::int64_t>::min(),
                           std::numeric_limits<std::int64_t>::max()}) {
            rejects([&] { (void)parallel_squares({value}, 1); }, "parallel square overflow");
            rejects([&] { (void)parallel_squares({1, 2, value, 4, 5, 6, 7, 8}, 8); },
                    "parallel square overflow");
        }

        rejects([] { (void)parallel_squares({1}, 0); }, "parallel worker limit exceeded");
        rejects([] { (void)parallel_squares({}, 9); }, "parallel worker limit exceeded");
        rejects([] { (void)parallel_squares(std::vector<std::int64_t>(vvm::max_parallel_items + 1), 1); },
                "parallel item limit exceeded");
        std::cout << "parallel tests passed (ordering, single worker, empty, bounded work, "
                     "100k items, signed overflow, partition failure)\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "parallel test failed: " << error.what() << '\n';
        return 1;
    }
}
