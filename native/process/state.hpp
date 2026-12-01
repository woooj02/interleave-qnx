#pragma once
#include "protocol.hpp"
#include <pthread.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>

namespace interleave::process {
struct Sample { std::uint64_t source, sequence, session; std::int64_t value; };
struct SharedState {
    pthread_mutex_t mutex;
    pthread_cond_t changed;
    Sample ring[8];
    unsigned ring_count;
    std::uint64_t boundary, boundary_session, boundary_source;
    std::uint64_t requested_session, replied_session;
    std::uint64_t cursor, gateway_source, gateway_session;
    unsigned ready, publisher_done, consumer_shutdown, consumer_ready, worker_release;
    unsigned packet_pending, packet_acknowledged;
    Sample packet;
    pid_t publisher_pid, gateway_pid, consumer_pid;
    unsigned preparations, remaining_logs;
    // Optional QNX connection-lifecycle profile. These are application inputs
    // and diagnostics; the coordinator independently queries the kernel verdict.
    pid_t coid_old_pid, coid_new_pid;
    int coid_old_channel, coid_new_channel, coid_original, coid_replacement;
    unsigned coid_old_ready, coid_new_ready, coid_armed, coid_dead, coid_reconnected;
    unsigned coid_pulse_seen, coid_after_reconnect, coid_detach_attempted;
    int coid_pulse_code, coid_pulse_value, coid_pulse_query, coid_detach_return, coid_detach_errno;
    // Resource-manager notification case. The manager writes its own counters;
    // the reader writes its outcome. The coordinator reads both after the trial.
    unsigned notify_ready, notify_writes, notify_eagain_reads, notify_arm_requests;
    unsigned notify_arm_samples, notify_arm_ready, notify_triggers, notify_unread;
    unsigned notify_outcome, notify_pulse_seen;
    std::uint64_t notify_published_sequence, notify_received_sequence;
    std::int64_t notify_published_value, notify_received_value;
};

class Lock {
    SharedState& state_;
public:
    Lock(const Lock&) = delete;
    Lock& operator=(const Lock&) = delete;
    explicit Lock(SharedState& state) : state_(state) {
        timespec until{};
        require(clock_gettime(CLOCK_REALTIME, &until) == 0, "state_clock_failed");
        until.tv_sec += 3;
        require(pthread_mutex_timedlock(&state_.mutex, &until) == 0, "state_lock_timeout");
    }
    ~Lock() { pthread_mutex_unlock(&state_.mutex); }
    void wait() {
        timespec until{};
        require(clock_gettime(CLOCK_MONOTONIC, &until) == 0, "state_clock_failed");
        until.tv_sec += 3;
        require(pthread_cond_timedwait(&state_.changed, &state_.mutex, &until) == 0, "data_ack_timeout");
    }
};

class Memory {
    std::string name_;
    bool owner_;
    bool clean_ = false;
    bool unlinked_ = false;
    int fd_ = -1;
    SharedState* state_ = nullptr;
public:
    Memory(const Memory&) = delete;
    Memory& operator=(const Memory&) = delete;
    Memory(std::string name, bool owner) : name_(std::move(name)), owner_(owner) {
        fd_ = shm_open(name_.c_str(), O_RDWR | (owner ? O_CREAT | O_EXCL : 0), 0600);
        require(fd_ != -1, "shared_memory_open_failed");
        try {
            require(fcntl(fd_, F_SETFD, FD_CLOEXEC) == 0, "shared_memory_cloexec_failed");
            if (owner) require(ftruncate(fd_, sizeof(SharedState)) == 0, "shared_memory_size_failed");
            struct stat info{};
            require(fstat(fd_, &info) == 0 && info.st_size == sizeof(SharedState), "shared_memory_size_mismatch");
            void* mapping = mmap(nullptr, sizeof(SharedState), PROT_READ | PROT_WRITE, MAP_SHARED, fd_, 0);
            require(mapping != MAP_FAILED, "shared_memory_map_failed");
            state_ = static_cast<SharedState*>(mapping);
            if (owner) {
                std::memset(state_, 0, sizeof(*state_));
                pthread_mutexattr_t mutex_attr;
                require(pthread_mutexattr_init(&mutex_attr) == 0, "mutex_attribute_failed");
                require(pthread_mutexattr_setpshared(&mutex_attr, PTHREAD_PROCESS_SHARED) == 0 &&
                        pthread_mutex_init(&state_->mutex, &mutex_attr) == 0, "shared_mutex_failed");
                pthread_mutexattr_destroy(&mutex_attr);
                pthread_condattr_t cond_attr;
                require(pthread_condattr_init(&cond_attr) == 0, "condition_attribute_failed");
                require(pthread_condattr_setpshared(&cond_attr, PTHREAD_PROCESS_SHARED) == 0 &&
                        pthread_condattr_setclock(&cond_attr, CLOCK_MONOTONIC) == 0 &&
                        pthread_cond_init(&state_->changed, &cond_attr) == 0, "shared_condition_failed");
                pthread_condattr_destroy(&cond_attr);
            }
        } catch (...) {
            if (state_) munmap(state_, sizeof(SharedState));
            close(fd_);
            if (owner_) shm_unlink(name_.c_str());
            throw;
        }
    }
    ~Memory() {
        if (state_) {
            if (owner_ && clean_) {
                pthread_cond_destroy(&state_->changed);
                pthread_mutex_destroy(&state_->mutex);
            }
            munmap(state_, sizeof(SharedState));
        }
        if (fd_ != -1) close(fd_);
        if (owner_ && !unlinked_) shm_unlink(name_.c_str());
    }
    SharedState& state() { return *state_; }
    const std::string& name() const { return name_; }
    // Never destroy a condition variable whose waiters were killed mid-wait.
    // After all children exit, unlinking/unmapping the owned object retires it.
    void clean_exit() { clean_ = true; }
    void seal() {
        if (owner_ && !unlinked_) {
            require(shm_unlink(name_.c_str()) == 0, "shared_memory_unlink_failed");
            unlinked_ = true;
        }
    }
};

inline bool next_sample(const SharedState& state, Sample& sample) {
    for (unsigned i = 0; i < state.ring_count; ++i) {
        if (state.ring[i].source == state.gateway_source && state.ring[i].sequence > state.cursor) {
            sample = state.ring[i]; sample.session = state.gateway_session; return true;
        }
    }
    return false;
}
}  // namespace interleave::process
