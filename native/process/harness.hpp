#pragma once
#include "state.hpp"

namespace interleave::process {
// Versioned C++17 source interface. Rebuild the harness and client together;
// this does not promise a stable binary ABI between SDK versions.
constexpr unsigned HarnessApiVersion = 1;
constexpr unsigned RegistryProfile = 1;
constexpr unsigned GatewayProfile = 2;
constexpr unsigned CoidProfile = 4;
constexpr unsigned NotifyProfile = 8;  // QNX only: resource manager notification

struct WorkerConfig {
    std::string role, memory;
    std::uint64_t trial = 0, incarnation = 1;
    pid_t server = 0;
    int channel = -1;
    unsigned max_restarts = 1;
    std::array<int, 4> descriptors{{-1, -1, -1, -1}};
    Client client(unsigned actor) const {
        return Client(actor, trial, incarnation, descriptors.at(actor), server, channel);
    }
};

struct Application {
    unsigned api_version;
    const char* name;
    const char* variant;  // faulty or fixed is a comparison role, not a verdict.
    const char* source_manifest;  // JSON object with relative names and SHA-256s.
    unsigned profiles;
    void (*run_worker)(const WorkerConfig&, SharedState&);
};

// The executable re-enters this function in spawned worker processes. A worker
// callback must finish its actors with Client::done() before returning.
int run_application(int argc, char** argv, const Application& application);
}  // namespace interleave::process
