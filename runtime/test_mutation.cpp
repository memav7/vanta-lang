#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <random>
#include <stdexcept>
#include <string>
extern "C" int LLVMFuzzerTestOneInput(const uint8_t*, size_t);
int main(int argc, char** argv) {
    std::mt19937 rng(0x56414e54);
    size_t count = 0;
    auto run = [&](const std::string& s) {
        LLVMFuzzerTestOneInput(reinterpret_cast<const uint8_t*>(s.data()), s.size());
        ++count;
    };
    if (argc < 2) throw std::runtime_error("mutation corpus required");
    for (int i = 1; i < argc; ++i) {
        std::ifstream file(argv[i], std::ios::binary);
        if (!file) throw std::runtime_error("cannot open mutation corpus");
        const std::string seed((std::istreambuf_iterator<char>(file)), {});
        if (seed.empty() || seed.size() > 65000) throw std::runtime_error("invalid corpus size");
        run(seed);
        for (unsigned n = 0; n < 512; ++n) {
            std::string s = seed;
            // Deliberately include textual digit and opcode mutations,
            // truncations, deletions, byte flips, and inserted NUL/ASCII.
            const unsigned changes = 1 + rng() % 5;
            for (unsigned k = 0; k < changes; ++k) {
                auto pos = rng() % (s.size() + 1);
                switch (rng() % 5) {
                case 0: if (pos < s.size()) s[pos] ^= char(1u << (rng() % 8)); break;
                case 1: s.insert(pos, 1, char(rng() % 128)); break;
                case 2: if (pos < s.size()) s.erase(pos, 1 + rng() % 12); break;
                case 3: if (pos < s.size()) s[pos] = char('0' + rng() % 10); break;
                case 4: if (k == 0 && n % 8 == 0) s.resize(pos); break;
                }
            }
            run(s);
        }
    }
    std::cout << "bounded execution mutation inputs: " << count << "\n";
}
