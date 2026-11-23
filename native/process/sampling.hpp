#pragma once
#include <cstdint>

namespace interleave::process {
constexpr const char* SamplingPolicy = "uniform_enabled_splitmix64_v1";

// Portable deterministic random stream. Unsigned arithmetic intentionally wraps.
// Sampling is uniform over eligible actors, not over complete schedules.
class Sampler {
    std::uint64_t state_;
public:
    explicit Sampler(std::uint64_t seed) : state_(seed) {}
    std::uint64_t next() {
        std::uint64_t z = (state_ += UINT64_C(0x9e3779b97f4a7c15));
        z = (z ^ (z >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
        z = (z ^ (z >> 27)) * UINT64_C(0x94d049bb133111eb);
        return z ^ (z >> 31);
    }
    unsigned index(unsigned size) {
        // Rejection removes modulo bias, including for three eligible actors.
        std::uint64_t threshold = (std::uint64_t(0) - size) % size;
        std::uint64_t value;
        do { value = next(); } while (value < threshold);
        return static_cast<unsigned>(value % size);
    }
};
}  // namespace interleave::process
