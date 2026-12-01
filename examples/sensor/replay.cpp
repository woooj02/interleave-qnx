/* Sensor case: an old sample replayed after a restart overwrites a newer one.
 *
 * A sensor service restarts. Its latest-value slot survived in shared state (sequence 4) and its buffer
 * still holds sequence 5, which was never applied. On start-up a re-sync worker applies the buffered
 * sample, while the live publisher has already resumed and publishes sequence 6. Readers rely on the
 * slot never going backwards and on it ending at the newest sample.
 *
 * Faulty: the re-sync worker checks "is the buffered sample newer?" in one critical section and writes it
 * in a second one, so the live sample can land in between and then be overwritten by the older one.
 * Repaired: the comparison and the write happen in one critical section.
 * Ordinary test, no Interleave headers: every shared access is under a std::mutex. */
#include "repeat.hpp"
#include <mutex>
#include <thread>

namespace {
struct Sample { unsigned sequence; int value; };
}

int run_once(bool print) {
    std::mutex slot_mutex;
    Sample slot{4, 40};                 // survived the restart
    const Sample buffered{5, 50};       // left in the buffer, never applied
    const Sample live{6, 60};           // published after the restart
    unsigned first_read = 0, second_read = 0;

    auto resync = [&] {
#ifdef FIXED_REVISION
        std::lock_guard<std::mutex> lock(slot_mutex);
        if (buffered.sequence > slot.sequence) slot = buffered;
#else
        bool newer;
        { std::lock_guard<std::mutex> lock(slot_mutex); newer = buffered.sequence > slot.sequence; }
        if (newer) { std::lock_guard<std::mutex> lock(slot_mutex); slot = buffered; }
#endif
    };
    auto publisher = [&] {
        std::lock_guard<std::mutex> lock(slot_mutex);
        if (live.sequence > slot.sequence) slot = live;
    };
    auto reader = [&] {
        { std::lock_guard<std::mutex> lock(slot_mutex); first_read = slot.sequence; }
        { std::lock_guard<std::mutex> lock(slot_mutex); second_read = slot.sequence; }
    };
    std::thread a(resync), b(publisher), c(reader);
    a.join(); b.join(); c.join();
    if (print) std::cout << "reads=" << first_read << "," << second_read << " final=" << slot.sequence << "\n";
    if (second_read < first_read) return 42;    // a reader saw the sequence go backwards
    if (slot.sequence != live.sequence) return 44;  // the slot ended on an older sample than the newest
    return 0;
}

int main(int argc, char** argv) { return sensor_main(argc, argv, "sensor-replay"); }
