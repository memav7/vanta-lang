// libFuzzer target: native decoders that guest code can reach with arbitrary
// Bytes (packedDeserialize, gzipDecompress, zstdDecompress, utf8Decode,
// asciiDecode, latin1Decode, bytesFromHex) and the VCL1 column batch decoder.
// The first input byte selects the decoder, the next two set the output cap
// for decompressors, and the rest is the payload. Decoders may reject input
// with vd::Error; anything else is a bug. Successful decodes must re-encode
// consistently, which catches silent corruption as well as crashes.
#include "columnar.hpp"
#include "fast_codec.hpp"
#include <cstdint>
#include <cstdlib>
#include <string>
#include <string_view>
#include <vector>

namespace {
void check(bool ok) { if (!ok) std::abort(); }

vd::Bytes bytes(const uint8_t* data, size_t size) {
    return vd::Bytes(std::vector<vd::Octet>(data, data + size));
}

bool same_bytes(const vd::Bytes& a, const vd::Bytes& b) {
    if (a.size != b.size) return false;
    for (std::size_t i = 0; i < a.size; ++i) if (a.at(i) != b.at(i)) return false;
    return true;
}

void packed_round_trip(const vd::Packed& p) {
    const auto values = vd::unpack(p);
    check(values.size() == p.count);
    const auto again = vd::deserialize(vd::serialize(p));
    check(again.count == p.count);
    check(vd::unpack(again) == values);
    for (std::size_t i = 0; i < p.count; i += 1 + p.count / 16)
        check(vd::packedAt(p, static_cast<vd::I>(i)) == values[i]);
}
}  // namespace

extern "C" int LLVMFuzzerTestOneInput(const uint8_t* data, size_t size) {
    if (size < 3 || size > 65536 + 3) return 0;
    const unsigned selector = data[0] % 8;
    const vd::I cap = static_cast<vd::I>((data[1] << 8 | data[2]) * 16);  // 0 to ~1 MiB
    const uint8_t* payload = data + 3;
    const size_t length = size - 3;
    try {
        switch (selector) {
        case 0: packed_round_trip(vd::deserialize(bytes(payload, length))); break;
        case 1: {
            const auto out = vd::gunzip(bytes(payload, length), cap);
            check(static_cast<vd::I>(out.size) <= cap);
            break;
        }
        case 2: {
            const auto out = vd::zstdDecompress(bytes(payload, length), cap);
            check(static_cast<vd::I>(out.size) <= cap);
            break;
        }
        case 3: {
            const auto in = bytes(payload, length);
            check(same_bytes(vd::utf8Encode(vd::utf8Decode(in)), in));
            break;
        }
        case 4: {
            const auto in = bytes(payload, length);
            check(same_bytes(vd::encode8(vd::decode8(in, true), true), in));
            break;
        }
        case 5: {
            const auto in = bytes(payload, length);
            check(same_bytes(vd::encode8(vd::decode8(in, false), false), in));
            break;
        }
        case 6: {
            const std::string_view text(reinterpret_cast<const char*>(payload), length);
            const auto decoded = vd::fromHex(text);
            check(decoded.size * 2 == length);
            check(same_bytes(vd::fromHex(vd::toHex(decoded)), decoded));
            break;
        }
        case 7: {
            const auto batch = vd::ColumnBatch::fromWire(bytes(payload, length));
            check(batch.keys().count == batch.values().count);
            packed_round_trip(batch.keys());
            packed_round_trip(batch.values());
            break;
        }
        }
    } catch (const vd::Error&) {
        // Malformed, truncated or over-limit input: expected rejection.
    }
    return 0;
}
