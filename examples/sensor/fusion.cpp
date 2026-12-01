/* Sensor case: fusion pairs a camera frame with a lidar scan from a different moment.
 *
 * A producer publishes frame N to a camera slot and a lidar slot. The fusion stage reads both and must
 * only fuse a camera frame with the lidar scan of the same frame number.
 *
 * Faulty: each slot has its own mutex; the producer updates them one after the other and the fusion
 * stage reads them one after the other, so it can pair frame N with frame N-1.
 * Repaired: the pair is published and read under one mutex, so fusion always sees a matching pair.
 * Ordinary test, no Interleave headers: every shared access is under a std::mutex. */
#include "repeat.hpp"
#include <mutex>
#include <thread>

namespace {
struct Camera { unsigned frame; long exposure_us; };
struct Lidar { unsigned frame; unsigned points; };
}

int run_once(bool print) {
    std::mutex camera_mutex, lidar_mutex;
    Camera camera{0, 0};
    Lidar lidar{0, 0};
    unsigned fused_camera[2]{}, fused_lidar[2]{};

    auto producer = [&] {
        for (unsigned n = 1; n <= 2; ++n) {
#ifdef FIXED_REVISION
            std::lock_guard<std::mutex> pair(camera_mutex);
            camera = {n, long(n) * 33000};
            lidar = {n, 1000 * n};
#else
            { std::lock_guard<std::mutex> lock(camera_mutex); camera = {n, long(n) * 33000}; }
            { std::lock_guard<std::mutex> lock(lidar_mutex); lidar = {n, 1000 * n}; }
#endif
        }
    };
    auto fusion = [&] {
        for (unsigned i = 0; i < 2; ++i) {
#ifdef FIXED_REVISION
            std::lock_guard<std::mutex> pair(camera_mutex);
            fused_camera[i] = camera.frame; fused_lidar[i] = lidar.frame;
#else
            { std::lock_guard<std::mutex> lock(camera_mutex); fused_camera[i] = camera.frame; }
            { std::lock_guard<std::mutex> lock(lidar_mutex); fused_lidar[i] = lidar.frame; }
#endif
        }
    };
    std::thread a(producer), b(fusion);
    a.join(); b.join();
    if (print)
        for (unsigned i = 0; i < 2; ++i) std::cout << "camera=" << fused_camera[i] << " lidar=" << fused_lidar[i] << "\n";
    for (unsigned i = 0; i < 2; ++i) if (fused_camera[i] != fused_lidar[i]) return 42;  // mismatched pair fused
    return 0;
}

int main(int argc, char** argv) { return sensor_main(argc, argv, "sensor-fusion"); }
