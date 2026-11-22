#pragma once
#include <array>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>

namespace interleave::process {
inline std::uint32_t rotate(std::uint32_t value, unsigned count) {
    return (value >> count) | (value << (32 - count));
}

inline std::string sha256_file(const std::string& path) {
    constexpr std::array<std::uint32_t, 64> constants{{
        0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
        0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
        0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
        0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
        0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
        0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
        0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
        0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2}};
    std::array<std::uint32_t, 8> state{{0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,
                                      0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19}};
    auto compress = [&](const std::array<unsigned char, 64>& block) {
        std::array<std::uint32_t, 64> words{};
        for (unsigned i = 0; i < 16; ++i)
            words[i] = (std::uint32_t(block[4*i]) << 24) | (std::uint32_t(block[4*i+1]) << 16) |
                       (std::uint32_t(block[4*i+2]) << 8) | block[4*i+3];
        for (unsigned i = 16; i < 64; ++i) {
            auto a = words[i-15], b = words[i-2];
            words[i] = words[i-16] + (rotate(a,7)^rotate(a,18)^(a>>3)) + words[i-7] +
                       (rotate(b,17)^rotate(b,19)^(b>>10));
        }
        auto a=state[0],b=state[1],c=state[2],d=state[3],e=state[4],f=state[5],g=state[6],h=state[7];
        for (unsigned i = 0; i < 64; ++i) {
            auto t1 = h + (rotate(e,6)^rotate(e,11)^rotate(e,25)) + ((e&f)^(~e&g)) + constants[i] + words[i];
            auto t2 = (rotate(a,2)^rotate(a,13)^rotate(a,22)) + ((a&b)^(a&c)^(b&c));
            h=g;g=f;f=e;e=d+t1;d=c;c=b;b=a;a=t1+t2;
        }
        state[0]+=a;state[1]+=b;state[2]+=c;state[3]+=d;state[4]+=e;state[5]+=f;state[6]+=g;state[7]+=h;
    };
    std::ifstream stream(path, std::ios::binary);
    if (!stream) throw std::runtime_error("runner_fingerprint_unavailable");
    std::uint64_t length = 0;
    std::array<unsigned char, 64> block{};
    std::streamsize count;
    while (true) {
        stream.read(reinterpret_cast<char*>(block.data()), block.size());
        count = stream.gcount(); length += static_cast<std::uint64_t>(count);
        if (count != 64) break;
        compress(block);
    }
    if (stream.bad()) throw std::runtime_error("runner_fingerprint_read_failed");
    block[static_cast<unsigned>(count)] = 0x80;
    for (unsigned i = static_cast<unsigned>(count) + 1; i < 64; ++i) block[i] = 0;
    if (count >= 56) { compress(block); block.fill(0); }
    std::uint64_t bits = length * 8;
    for (unsigned i = 0; i < 8; ++i) block[63-i] = static_cast<unsigned char>(bits >> (i*8));
    compress(block);
    std::ostringstream output;
    output << std::hex << std::setfill('0');
    for (auto value : state) output << std::setw(8) << value;
    return output.str();
}
}  // namespace interleave::process
