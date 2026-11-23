#pragma once
#include "harness.hpp"
#include <nlohmann/json.hpp>
#include <signal.h>

namespace interleave::process {
#ifdef __QNXNTO__
// Runs in the coordinator, outside the connection manager being tested.
inline nlohmann::json connection_snapshot(pid_t owner, int coid) {
    struct _server_info info{};
    int returned = ConnectServerInfo(owner, coid, &info);
    return {{"owner_pid", owner}, {"requested_coid", coid}, {"returned_coid", returned},
        {"server_pid", info.pid}, {"server_channel", info.chid}, {"flags", static_cast<unsigned short>(info.flags)},
        {"dead_flag", _NTO_COF_DEAD}};
}

inline int peer_request(pid_t server, int channel, int operation) {
    int coid = ConnectAttach(0, server, channel, _NTO_SIDE_CHANNEL, 0);
    if (coid < 0) return -1;
    std::uint64_t timeout = 1000000000;
    int reply = -1;
    if (TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY,
                     nullptr, &timeout, nullptr) != 0 ||
            MsgSend(coid, &operation, sizeof(operation), &reply, sizeof(reply)) != 0) reply = -1;
    ConnectDetach(coid);
    return reply;
}

inline nlohmann::json endpoint_snapshot(pid_t server, int channel, int generation) {
    return {{"pid", server}, {"channel", channel}, {"generation", generation},
        {"alive", kill(server, 0) == 0}, {"observer_reply", peer_request(server, channel, 1)}};
}
#endif
}  // namespace interleave::process
