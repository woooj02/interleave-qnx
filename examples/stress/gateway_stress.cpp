// Ordinary-scheduling stress baseline for the gateway readiness/cursor race.
//
// No Interleave checkpoints, controller or preload: the OS scheduler decides every order. A supervisor starts a
// publisher, a consumer and a gateway as separate processes over process-shared memory, kills the gateway at a
// seeded random moment, and starts a replacement. The replacement asks the publisher for a freshness boundary,
// then activates. The faulty build makes the session ready before installing its forwarding cursor (the same
// defect as the controlled gateway case); the repaired build installs the cursor first. The consumer records what
// it received; after each run the supervisor checks that every sample delivered in the new session is strictly
// above the publisher's captured boundary, and that the repaired build still delivers fresh data.
//
// --window-us widens the gap between "ready" and "cursor installed" with a sleep. It is a positive control that
// shows the checker detects stale delivery when the race window is open; it is not part of the ordinary cohorts.
//
// QNX 8: q++ -Vgcc_ntox86_64 -std=gnu++17 -O2 gateway_stress.cpp [-DFIXED_REVISION]   (pthread is part of libc)
// Linux sanity build: c++ -std=gnu++17 -O2 -pthread -DPOLL_WAIT gateway_stress.cpp [-DFIXED_REVISION]
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <pthread.h>
#include <signal.h>
#include <string>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {
#ifdef FIXED_REVISION
constexpr bool Fixed = true;
#else
constexpr bool Fixed = false;
#endif
constexpr uint32_t Source = 7, RingSize = 256, LogSize = 4096, AfterCapture = 5, MaxSequence = 200000;

struct Delivered { uint32_t sequence, source, session; };
struct Shared {
    pthread_mutex_t mutex;
    // Each waiting role has its own condition variable. A killed gateway can leave its own condition variable
    // unusable (seen on QNX as EINVAL, and as a hang with glibc), so it is recreated before the replacement starts.
    pthread_cond_t consumer_changed, gateway_changed;
    uint32_t ring[RingSize];  // ring[sequence % RingSize] == sequence while retained
    uint32_t last;            // last published sequence
    uint32_t requested_session, boundary, boundary_session, publisher_done;
    uint32_t session, ready, cursor, source;  // gateway state, rebuilt by each incarnation
    uint32_t packet_pending, packet_sequence, packet_source, packet_session, shutdown;
    Delivered log[LogSize];
    uint32_t log_count, owner_died, timeouts, overflow;
};

Shared* shared = nullptr;
unsigned window_us = 0;

void recover(int result) {
    if (result == EOWNERDEAD) { pthread_mutex_consistent(&shared->mutex); ++shared->owner_died; }
    else if (result != 0 && result != ETIMEDOUT) { std::fprintf(stderr, "mutex error %d\n", result); std::_Exit(70); }
}
void lock() { recover(pthread_mutex_lock(&shared->mutex)); }
void unlock() { pthread_mutex_unlock(&shared->mutex); }
void broadcast() { pthread_cond_broadcast(&shared->consumer_changed); pthread_cond_broadcast(&shared->gateway_changed); }
// Waits up to 5 s for a change; a timeout is recorded and makes the run an execution error, never a pass.
// -DPOLL_WAIT replaces the condition wait with a 50 us sleep (an optional variant, not used for the QNX cohorts).
bool wait_change(pthread_cond_t* changed) {
#ifdef POLL_WAIT
    static thread_local unsigned polls = 0;
    unlock();
    usleep(50);
    lock();
    if (++polls < 100000) return true;
    polls = 0; ++shared->timeouts; return false;
#endif
    timespec until{};
    clock_gettime(CLOCK_MONOTONIC, &until);
    until.tv_sec += 5;
    int result = pthread_cond_timedwait(changed, &shared->mutex, &until);
    recover(result);
    if (result == ETIMEDOUT) { ++shared->timeouts; return false; }
    return true;
}

void publisher(unsigned think_us) {
    uint32_t captured_at = 0;
    for (uint32_t sequence = 1; sequence < MaxSequence; ++sequence) {
        lock();
        shared->ring[sequence % RingSize] = sequence;
        shared->last = sequence;
        if (shared->requested_session && shared->boundary_session != shared->requested_session) {
            shared->boundary = sequence;  // the publisher's own watermark for the new session
            shared->boundary_session = shared->requested_session;
            captured_at = sequence;
        }
        broadcast();
        unlock();
        if (captured_at && sequence >= captured_at + AfterCapture) break;
        if (think_us) usleep(think_us); else sched_yield();
    }
    lock();
    shared->publisher_done = 1;
    broadcast();
    unlock();
}

void consumer() {
    lock();
    while (true) {
        while (!shared->packet_pending && !shared->shutdown) wait_change(&shared->consumer_changed);
        if (!shared->packet_pending) break;
        if (shared->log_count < LogSize)
            shared->log[shared->log_count++] = {shared->packet_sequence, shared->packet_source, shared->packet_session};
        else ++shared->overflow;
        shared->packet_pending = 0;
        broadcast();
    }
    unlock();
}

// Smallest retained sequence above the cursor, or 0.
uint32_t next_sample() {
    uint32_t oldest = shared->last >= RingSize ? shared->last - RingSize + 1 : 1;
    uint32_t candidate = shared->cursor + 1 > oldest ? shared->cursor + 1 : oldest;
    return candidate <= shared->last && shared->ring[candidate % RingSize] == candidate ? candidate : 0;
}

void* forwarder(void*) {
    lock();
    while (true) {
        uint32_t sample = 0;
        while (!(shared->ready && ((sample = next_sample()) || shared->publisher_done)) && !shared->shutdown) {
            if (!wait_change(&shared->gateway_changed)) break;
        }
        if (!sample) break;
        while (shared->packet_pending && !shared->shutdown) { if (!wait_change(&shared->gateway_changed)) break; }
        if (shared->shutdown) break;
        shared->packet_sequence = sample;
        shared->packet_source = shared->source;
        shared->packet_session = shared->session;
        shared->packet_pending = 1;
        shared->cursor = sample;
        broadcast();
    }
    unlock();
    return nullptr;
}

void* activation(void*) {
    lock();
    uint32_t session = shared->session;
    shared->requested_session = session;
    broadcast();
    while (shared->boundary_session != session) { if (!wait_change(&shared->gateway_changed)) { unlock(); return nullptr; } }
    uint32_t boundary = shared->boundary;
    if (Fixed) {
        shared->source = Source;
        shared->cursor = boundary;
        shared->ready = 1;
        broadcast();
        unlock();
    } else {
        shared->source = Source;
        shared->ready = 1;  // defect: readiness is visible before the cursor is installed
        broadcast();
        unlock();
        if (window_us) usleep(window_us);
        lock();
        shared->cursor = boundary;
        unlock();
    }
    return nullptr;
}

void gateway(uint32_t incarnation) {
    lock();
    shared->session = incarnation;
    shared->ready = incarnation == 1;
    shared->cursor = 0;
    shared->source = incarnation == 1 ? Source : 0;
    unlock();
    pthread_t forward{}, activate{};
    pthread_create(&forward, nullptr, forwarder, nullptr);
    if (incarnation > 1) pthread_create(&activate, nullptr, activation, nullptr);
    if (incarnation > 1) pthread_join(activate, nullptr);
    pthread_join(forward, nullptr);
}

void init_condition(pthread_cond_t* condition) {
    pthread_condattr_t attributes;
    pthread_condattr_init(&attributes);
    pthread_condattr_setpshared(&attributes, PTHREAD_PROCESS_SHARED);
    pthread_condattr_setclock(&attributes, CLOCK_MONOTONIC);
    pthread_cond_init(condition, &attributes);
    pthread_condattr_destroy(&attributes);
}

template <typename F> pid_t spawn(F body) {
    pid_t pid = fork();
    if (pid == 0) { body(); std::_Exit(0); }
    if (pid < 0) { std::perror("fork"); std::_Exit(71); }
    return pid;
}

uint64_t splitmix(uint64_t& state) {
    uint64_t z = (state += 0x9E3779B97F4A7C15ull);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
    return z ^ (z >> 31);
}

struct Outcome { bool stale = false, no_fresh = false, error = false; uint32_t delivered = 0, boundary = 0; };

Outcome run_once(unsigned kill_us, unsigned think_us) {
    std::memset(shared, 0, sizeof(Shared));
    pthread_mutexattr_t mutex_attributes;
    pthread_mutexattr_init(&mutex_attributes);
    pthread_mutexattr_setpshared(&mutex_attributes, PTHREAD_PROCESS_SHARED);
    pthread_mutexattr_setrobust(&mutex_attributes, PTHREAD_MUTEX_ROBUST);
    pthread_mutex_init(&shared->mutex, &mutex_attributes);
    init_condition(&shared->consumer_changed);
    init_condition(&shared->gateway_changed);

    pid_t consumer_pid = spawn(consumer);
    pid_t publisher_pid = spawn([think_us] { publisher(think_us); });
    pid_t first = spawn([] { gateway(1); });
    usleep(kill_us);
    kill(first, SIGKILL);  // process replacement: shared memory and the other services survive
    int status = 0;
    waitpid(first, &status, 0);
    lock();
    std::memset(&shared->gateway_changed, 0, sizeof(shared->gateway_changed));
    init_condition(&shared->gateway_changed);  // only the dead gateway waited on it
    unlock();
    pid_t replacement = spawn([] { gateway(2); });
    Outcome outcome;
    waitpid(replacement, &status, 0);
    outcome.error |= !WIFEXITED(status) || WEXITSTATUS(status) != 0;
    waitpid(publisher_pid, &status, 0);
    outcome.error |= !WIFEXITED(status) || WEXITSTATUS(status) != 0;
    lock();
    shared->shutdown = 1;
    broadcast();
    unlock();
    waitpid(consumer_pid, &status, 0);
    outcome.error |= !WIFEXITED(status) || WEXITSTATUS(status) != 0;
    outcome.error |= shared->timeouts != 0 || shared->overflow != 0 || shared->boundary_session != 2;
    outcome.boundary = shared->boundary;
    for (uint32_t i = 0; i < shared->log_count; ++i) {
        const Delivered& item = shared->log[i];
        if (item.session != 2) continue;
        ++outcome.delivered;
        if (item.source != Source || item.sequence <= shared->boundary) outcome.stale = true;
    }
    uint32_t fresh = 0;
    for (uint32_t i = 0; i < shared->log_count; ++i)
        if (shared->log[i].session == 2 && shared->log[i].source == Source && shared->log[i].sequence > shared->boundary) ++fresh;
    outcome.no_fresh = fresh == 0;
    pthread_cond_destroy(&shared->consumer_changed);
    pthread_cond_destroy(&shared->gateway_changed);
    pthread_mutex_destroy(&shared->mutex);
    return outcome;
}

unsigned option(int argc, char** argv, const char* name, unsigned fallback) {
    for (int i = 1; i + 1 < argc; ++i) if (std::strcmp(argv[i], name) == 0) return static_cast<unsigned>(std::strtoul(argv[i + 1], nullptr, 10));
    return fallback;
}
}  // namespace

int main(int argc, char** argv) {
    unsigned repeat = option(argc, argv, "--repeat", 100), seed = option(argc, argv, "--seed", 1);
    unsigned kill_max_us = option(argc, argv, "--kill-max-us", 20000), think_us = option(argc, argv, "--think-us", 200);
    window_us = option(argc, argv, "--window-us", 0);
    void* memory = mmap(nullptr, sizeof(Shared), PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    if (memory == MAP_FAILED) { std::perror("mmap"); return 71; }
    shared = static_cast<Shared*>(memory);
    uint64_t random = seed;
    unsigned stale = 0, no_fresh = 0, errors = 0, first_stale = 0, owner_died = 0;
    timespec start{}, end{};
    clock_gettime(CLOCK_MONOTONIC, &start);
    for (unsigned run = 1; run <= repeat; ++run) {
        unsigned kill_us = kill_max_us ? static_cast<unsigned>(splitmix(random) % (kill_max_us + 1)) : 0;
        Outcome outcome = run_once(kill_us, think_us);
        owner_died += shared->owner_died;
        if (outcome.error) { ++errors; continue; }  // an execution error is never counted as clean or stale
        if (outcome.stale) { ++stale; if (!first_stale) first_stale = run; }
        if (outcome.no_fresh) ++no_fresh;
    }
    clock_gettime(CLOCK_MONOTONIC, &end);
    double seconds = (end.tv_sec - start.tv_sec) + (end.tv_nsec - start.tv_nsec) / 1e9;
    std::printf("{\"method\":\"ordinary-os-scheduling\",\"variant\":\"%s\",\"runs\":%u,\"stale_runs\":%u,"
                "\"first_stale_run\":%u,\"no_fresh_runs\":%u,\"execution_errors\":%u,\"owner_died\":%u,"
                "\"seed\":%u,\"kill_max_us\":%u,\"think_us\":%u,\"window_us\":%u,\"seconds\":%.3f}\n",
                Fixed ? "fixed" : "faulty", repeat, stale, first_stale, no_fresh, errors, owner_died, seed,
                kill_max_us, think_us, window_us, seconds);
    if (errors) return 2;
    if (stale || (Fixed && no_fresh)) return 1;
    return 0;
}
