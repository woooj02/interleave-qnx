#include "protocol.hpp"
#include <nlohmann/json.hpp>
#include <atomic>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <signal.h>
#include <spawn.h>
#include <sys/wait.h>
#include <thread>

extern char** environ;
using namespace interleave::process;
using json = nlohmann::json;

namespace {
int thread_descriptor(Server& server) {
    server.prepare(0);
    int descriptor = -1;
#ifndef __QNXNTO__
    descriptor = dup(server.child_fd(0));
    require(descriptor != -1, "probe_descriptor_failed");
    server.spawned(0);
#endif
    return descriptor;
}

json timeout_probe() {
    Server server;
    int descriptor = thread_descriptor(server);
    std::atomic<bool> timed_out{false};
    std::thread sender([&] {
        try {
            Client client(0, 41, 1, descriptor, getpid(), server.channel(), 100);
            client.arrive(Point::BeforeEntry);
        } catch (const std::exception& error) {
            std::string reason(error.what());
            timed_out = reason == "control_send_timeout" ||
                        reason == "control_send_failed_errno_" + std::to_string(ETIMEDOUT);
        }
    });
    bool late_reply_failed = false;
    try {
        Received request = server.receive(Clock::now() + std::chrono::seconds(2));
        sender.join();
        try { server.reply(request); }
        catch (const std::exception&) { late_reply_failed = true; }
    } catch (const std::exception&) {}
    if (sender.joinable()) sender.join();
    return {{"sender_timeout_observed", bool(timed_out)}, {"late_reply_rejected", late_reply_failed}};
}

bool stale_grant_probe() {
    auto server = std::make_unique<Server>();
    int descriptor = thread_descriptor(*server);
    int channel = server->channel();
    std::atomic<bool> rejected{false};
    std::thread sender([&] {
        try {
            Client client(0, 42, 2, descriptor, getpid(), channel);
            client.arrive(Point::BeforeEntry);
        } catch (const std::exception& error) { rejected = std::string(error.what()) == "control_identity_mismatch"; }
    });
    bool replied = false;
    try {
        Received request = server->receive(Clock::now() + std::chrono::seconds(2));
        request.frame.incarnation = 1; // Deliberately stale grant, never a campaign discovery.
        server->reply(request); replied = true;
    } catch (const std::exception&) {}
    server.reset(); sender.join();
    return replied && rejected;
}

bool abort_probe() {
    auto server = std::make_unique<Server>();
    int descriptor = thread_descriptor(*server);
    int channel = server->channel();
    std::atomic<bool> released{false};
    std::thread sender([&] {
        try {
            Client client(0, 43, 1, descriptor, getpid(), channel);
            client.arrive(Point::BeforeEntry);
        } catch (const std::exception&) { released = true; }
    });
    bool received = false;
    try { server->receive(Clock::now() + std::chrono::seconds(2)); received = true; }
    catch (const std::exception&) {}
    server.reset(); sender.join();
    return received && released;
}

int hold_server(int descriptor, int socket) {
    Server server;
#ifndef __QNXNTO__
    server.adopt_probe_endpoint(socket);
#else
    (void)socket;
#endif
    int channel = server.channel();
    require(write(descriptor, &channel, sizeof(channel)) == sizeof(channel), "probe_ready_failed");
    server.receive(Clock::now() + std::chrono::seconds(3));
    int received = 1;
    require(write(descriptor, &received, sizeof(received)) == sizeof(received), "probe_ready_failed");
    while (true) pause();
}

bool coordinator_death_probe(const std::string& executable) {
    int ready[2];
    require(pipe(ready) == 0, "probe_pipe_failed");
    for (int fd : ready) require(fcntl(fd, F_SETFD, FD_CLOEXEC) == 0, "probe_cloexec_failed");
    int connection = -1, peer = -1;
#ifndef __QNXNTO__
    int pair[2];
    require(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, pair) == 0, "probe_socket_failed");
    peer = pair[0]; connection = pair[1];
    for (int fd : pair) require(fcntl(fd, F_SETFD, FD_CLOEXEC) == 0, "probe_cloexec_failed");
#endif
    posix_spawn_file_actions_t actions;
    require(posix_spawn_file_actions_init(&actions) == 0, "probe_spawn_failed");
    require(posix_spawn_file_actions_adddup2(&actions, ready[1], 200) == 0, "probe_spawn_failed");
    if (peer != -1) require(posix_spawn_file_actions_adddup2(&actions, peer, 201) == 0, "probe_spawn_failed");
    std::vector<std::string> args{executable, "--hold-server", "200", peer != -1 ? "201" : "-1"};
    std::vector<char*> pointers;
    for (auto& arg : args) pointers.push_back(arg.data());
    pointers.push_back(nullptr);
    pid_t child;
    int error = posix_spawn(&child, executable.c_str(), &actions, nullptr, pointers.data(), environ);
    posix_spawn_file_actions_destroy(&actions);
    close(ready[1]);
    if (peer != -1) close(peer);
    require(error == 0, "probe_spawn_failed");
    int channel = -1;
    if (read(ready[0], &channel, sizeof(channel)) != sizeof(channel)) {
        close(ready[0]); kill(child, SIGKILL); waitpid(child, nullptr, 0); return false;
    }
    std::atomic<bool> message_received{false};
    std::thread killer([&] {
        int marker = 0;
        message_received = read(ready[0], &marker, sizeof(marker)) == sizeof(marker) && marker == 1;
        kill(child, SIGKILL);
    });
    bool released = false;
    try {
        Client client(0, 44, 1, connection, child, channel, 2000);
        client.arrive(Point::BeforeEntry);
    } catch (const std::exception&) { released = true; }
    killer.join(); close(ready[0]);
    int status = 0;
    require(waitpid(child, &status, 0) == child, "probe_wait_failed");
    return message_received && released && WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL;
}
}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc == 4 && std::string(argv[1]) == "--hold-server") return hold_server(std::stoi(argv[2]), std::stoi(argv[3]));
        require(argc == 1, "unexpected_probe_argument");
        char* path = realpath(argv[0], nullptr);
        require(path != nullptr, "probe_path_failed");
        std::string executable(path); free(path);
        json timeout = timeout_probe();
        bool stale = stale_grant_probe(), abort = abort_probe(), death = coordinator_death_probe(executable);
        bool passed = timeout["sender_timeout_observed"].get<bool>() && timeout["late_reply_rejected"].get<bool>() && stale && abort && death;
        std::cout << json{{"schema_version", 1}, {"platform", Platform}, {"probe", "control-lifecycle"},
            {"receive_handle_bytes", sizeof(ReceiveHandle)}, {"timeout", timeout}, {"stale_grant_rejected", stale},
            {"channel_abort_releases_sender", abort}, {"coordinator_death_releases_sender", death}, {"passed", passed}}.dump() << '\n';
        return passed ? 0 : 2;
    } catch (const std::exception& error) {
        std::cerr << "control probe failed: " << error.what() << '\n'; return 2;
    }
}
