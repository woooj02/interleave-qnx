#include "harness.hpp"
#include "build_metadata.hpp"
#include <exception>
#include <iostream>
#include <mutex>
#include <signal.h>
#include <spawn.h>
#include <sys/wait.h>
#include <thread>

extern char** environ;

using namespace interleave::process;
namespace {
#ifdef FIXED_REVISION
constexpr bool Fixed = true;
#else
constexpr bool Fixed = false;
#endif

int ping(int coid) {
    std::uint64_t timeout = 1000000000;
    require(TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY,
                         nullptr, &timeout, nullptr) == 0, "peer_timer_failed");
    int request = 1, reply = -1;
    require(MsgSend(coid, &request, sizeof(request), &reply, sizeof(reply)) == 0, "peer_ping_failed");
    return reply;
}

void peer(const WorkerConfig& config, SharedState& state) {
    const int owner = ConnectAttach(0, config.server, config.channel, _NTO_SIDE_CHANNEL, 0);
    require(owner >= 0, "peer_owner_connection_failed");
    int channel = ChannelCreate(0);
    require(channel >= 0, "peer_channel_failed");
    {
        Lock lock(state);
        if (config.incarnation == 1) {
            state.coid_old_channel = channel; state.coid_old_ready = 1;
        } else {
            state.coid_new_channel = channel; state.coid_new_ready = 1;
        }
        pthread_cond_broadcast(&state.changed);
    }
    for (;;) {
        // A peer has no actor MsgSend to unblock when its coordinator dies.
        // Retain this connection for the peer's whole lifetime. Its kernel
        // object identifies the original coordinator even after PID reuse.
        require(ConnectServerInfo(0, owner, nullptr) == owner, "connection_coordinator_lost");
        std::uint64_t timeout = 500000000;
        require(TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, nullptr, &timeout, nullptr) == 0,
                "peer_receive_timer_failed");
        int request = 0;
        rcvid_t received = MsgReceive(channel, &request, sizeof(request), nullptr);
        if (received == -1 && errno == ETIMEDOUT) continue;
        require(received > 0, "peer_receive_failed");
        int generation = static_cast<int>(config.incarnation);
        require(MsgReply(received, 0, &generation, sizeof(generation)) == 0, "peer_reply_failed");
        if (request == -1) break;
    }
    require(ChannelDestroy(channel) == 0, "peer_channel_cleanup_failed");
    require(ConnectDetach(owner) == 0, "peer_owner_cleanup_failed");
}

void manager(const WorkerConfig& config, SharedState& state) {
    // This is the only COID_DISCONNECT channel in this process. No application
    // code synthesizes a death pulse; the coordinator destroys the old server.
    int events = ChannelCreate(_NTO_CHF_COID_DISCONNECT);
    require(events >= 0, "notification_channel_failed");
    int current;
    {
        Lock lock(state);
        while (!state.coid_old_ready) lock.wait();
        current = ConnectAttach(0, state.coid_old_pid, state.coid_old_channel, _NTO_SIDE_CHANNEL, 0);
        require(current >= 0 && ping(current) == 1, "initial_connection_failed");
        state.coid_original = current;
    }
    const int original = current;
    std::mutex connections;
    std::exception_ptr errors[2];
    std::thread notification([&] {
        try {
            auto client = config.client(0);
            client.arrive(Point::CoidArm);
            { Lock lock(state); state.coid_armed = 1; }
            if (config.max_restarts) {
                client.arrive(Point::CoidReceive);
                struct _pulse pulse{};
                std::uint64_t timeout = 1000000000;
                require(TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, nullptr, &timeout, nullptr) == 0,
                        "notification_timer_failed");
                require(MsgReceive(events, &pulse, sizeof(pulse), nullptr) == 0 &&
                        pulse.code == _PULSE_CODE_COIDDEATH && pulse.value.sival_int == original,
                        "unexpected_kernel_notification");
                client.arrive(Point::CoidCleanup);
                // Query and cleanup share the same application mutex as ID
                // replacement. A check outside this lock would add a new race.
                std::lock_guard<std::mutex> connection_lock(connections);
                int query = ConnectServerInfo(0, pulse.value.sival_int, nullptr);
                const bool detach = !Fixed || query != pulse.value.sival_int;
                errno = 0;
                int detached = detach ? ConnectDetach(pulse.value.sival_int) : 0;
                int detach_error = detach && detached != 0 ? errno : 0;
                if (detach && detached == 0 && current == pulse.value.sival_int) current = -1;
                {
                    Lock lock(state);
                    state.coid_pulse_seen = 1; state.coid_pulse_code = pulse.code;
                    state.coid_pulse_value = pulse.value.sival_int; state.coid_pulse_query = query;
                    state.coid_after_reconnect = state.coid_reconnected;
                    state.coid_detach_attempted = detach; state.coid_detach_return = detached;
                    state.coid_detach_errno = detach_error;
                }
            }
            client.done();
        } catch (...) { errors[0] = std::current_exception(); }
    });
    std::thread reconnect([&] {
        try {
            auto client = config.client(1);
            client.arrive(Point::CoidReconnect);
            if (config.max_restarts) {
                std::lock_guard<std::mutex> connection_lock(connections);
                if (current >= 0) require(ConnectDetach(current) == 0, "retired_connection_cleanup_failed");
                Lock lock(state);
                while (!state.coid_new_ready) lock.wait();
                current = ConnectAttach(0, state.coid_new_pid, state.coid_new_channel, _NTO_SIDE_CHANNEL, 0);
                require(current >= 0 && ping(current) == 2, "replacement_connection_failed");
                state.coid_replacement = current; state.coid_reconnected = 1;
            }
            client.done();
        } catch (...) { errors[1] = std::current_exception(); }
    });
    notification.join(); reconnect.join();
    for (const auto& error : errors) if (error) std::rethrow_exception(error);
    // Keep the observed connection and event channel alive until the separate
    // coordinator completes its final kernel-table query and endpoint probe.
}

void worker(const WorkerConfig& config, SharedState& state) {
    if (config.role == "coid-peer") peer(config, state);
    else if (config.role == "coid-manager") manager(config, state);
    else throw std::runtime_error("unsupported_connection_role");
}

int parent_loss_probe(const char* executable) {
    int descriptors[2];
    require(pipe(descriptors) == 0, "probe_pipe_failed");
    pid_t controller = fork();
    require(controller >= 0, "probe_controller_failed");
    if (controller == 0) {
        close(descriptors[0]);
        try {
            Server control;
            const std::string memory = "/interleave-" + std::to_string(getpid()) + "-1";
            Memory owned(memory, true);
            std::vector<std::string> args{executable, "--worker", "--role", "coid-peer", "--memory", memory,
                "--trial", "1", "--incarnation", "1", "--server", std::to_string(getpid()),
                "--channel", std::to_string(control.channel()), "--restarts", "0"};
            for (unsigned i = 0; i < 4; ++i) {
                args.push_back("--fd" + std::to_string(i)); args.push_back("-1");
            }
            std::vector<char*> pointers;
            for (auto& arg : args) pointers.push_back(arg.data());
            pointers.push_back(nullptr);
            pid_t child;
            require(posix_spawn(&child, executable, nullptr, nullptr, pointers.data(), environ) == 0,
                    "probe_peer_spawn_failed");
            { Lock lock(owned.state()); while (!owned.state().coid_old_ready) lock.wait(); }
            require(write(descriptors[1], &child, sizeof(child)) == sizeof(child), "probe_identity_failed");
            _exit(0);  // Deliberately bypass the owning Memory destructor.
        } catch (...) { _exit(92); }
    }
    close(descriptors[1]);
    pollfd descriptor{descriptors[0], POLLIN, 0};
    require(poll(&descriptor, 1, 4000) > 0, "probe_peer_start_timeout");
    pid_t child = 0;
    require(read(descriptors[0], &child, sizeof(child)) == sizeof(child) && child > 0, "probe_peer_identity_missing");
    close(descriptors[0]);
    int status = 0;
    require(waitpid(controller, &status, 0) == controller && WIFEXITED(status) && WEXITSTATUS(status) == 0,
            "probe_controller_exit_failed");
    const std::string memory = "/interleave-" + std::to_string(controller) + "-1";
    const auto deadline = Clock::now() + std::chrono::seconds(6);
    bool exited = false, unlinked = false;
    do {
        exited = kill(child, 0) == -1 && errno == ESRCH;
        int fd = shm_open(memory.c_str(), O_RDWR, 0);
        unlinked = fd == -1 && errno == ENOENT;
        if (fd >= 0) close(fd);
        if (exited && unlinked) break;
        timespec pause{0, 50000000}; nanosleep(&pause, nullptr);
    } while (Clock::now() < deadline);
    std::cout << std::boolalpha << "{\"schema_version\":1,\"platform\":\"qnx\",\"peer_exit_after_coordinator_loss\":"
              << exited << ",\"shared_memory_unlinked\":" << unlinked << ",\"passed\":" << (exited && unlinked) << "}\n";
    return exited && unlinked ? 0 : 2;
}
}  // namespace

int main(int argc, char** argv) {
    if (argc == 2 && std::string(argv[1]) == "--probe-parent-loss") {
        try { return parent_loss_probe(argv[0]); }
        catch (...) { std::cerr << "Connection parent-loss probe incomplete\n"; return 2; }
    }
    const Application application{HarnessApiVersion, "qnx-coid-recovery", Fixed ? "fixed" : "faulty",
                                  INTERLEAVE_SOURCE_MANIFEST, CoidProfile, worker};
    return run_application(argc, argv, application);
}
