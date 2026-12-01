/* Sensor case: a reader copies a torn IMU sample, half one update and half the next.
 *
 * The publisher writes each sample's sequence and acceleration, then its timestamp. A reader copies the
 * whole sample under the same mutex. A consistent sample has acceleration and timestamp that belong to
 * its sequence number.
 *
 * Faulty: the measurement and the timestamp are written in two critical sections, so a reader can copy a
 * sample whose timestamp still belongs to the previous update.
 * Repaired: the whole sample is written in one critical section.
 * Ordinary test, no Interleave headers: every shared access is under a std::mutex. */
#include "repeat.hpp"
#include <mutex>
#include <thread>

namespace {
struct Imu { unsigned sequence; int accel[3]; long stamp_us; };
bool consistent(const Imu& s) {
    return s.accel[0] == int(s.sequence) && s.accel[1] == 2 * int(s.sequence) &&
           s.accel[2] == 3 * int(s.sequence) && s.stamp_us == long(s.sequence) * 1000;
}
}

int run_once(bool print) {
    std::mutex sample_mutex;
    Imu sample{0, {0, 0, 0}, 0};
    Imu copies[2]{};

    auto publisher = [&] {
        for (unsigned n = 1; n <= 2; ++n) {
#ifdef FIXED_REVISION
            std::lock_guard<std::mutex> lock(sample_mutex);
            sample.sequence = n; sample.accel[0] = int(n); sample.accel[1] = 2 * int(n); sample.accel[2] = 3 * int(n);
            sample.stamp_us = long(n) * 1000;
#else
            { std::lock_guard<std::mutex> lock(sample_mutex);
              sample.sequence = n; sample.accel[0] = int(n); sample.accel[1] = 2 * int(n); sample.accel[2] = 3 * int(n); }
            { std::lock_guard<std::mutex> lock(sample_mutex); sample.stamp_us = long(n) * 1000; }
#endif
        }
    };
    auto reader = [&] {
        for (auto& copy : copies) { std::lock_guard<std::mutex> lock(sample_mutex); copy = sample; }
    };
    std::thread a(publisher), b(reader);
    a.join(); b.join();
    if (print)
        for (const auto& c : copies) std::cout << "seq=" << c.sequence << " stamp_us=" << c.stamp_us << "\n";
    for (const auto& c : copies) if (!consistent(c)) return 42;  // torn sample
    return 0;
}

int main(int argc, char** argv) { return sensor_main(argc, argv, "sensor-torn"); }
