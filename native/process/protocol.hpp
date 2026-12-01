#pragma once

#include <array>
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <string>
#include <vector>
#include <fcntl.h>
#include <poll.h>
#include <sys/types.h>
#include <unistd.h>
#ifdef __QNXNTO__
#include <sys/neutrino.h>
#else
#include <sys/socket.h>
#endif

namespace interleave::process {
using Clock = std::chrono::steady_clock;
constexpr unsigned ProtocolVersion = 1;
constexpr const char* CompletionPolicy = "continue_enabled_else_lowest_v1";
// Opt-in: an actor that the previous grant made runnable runs next at no switch cost, approximating QNX
// handing a released mutex to a woken equal-priority waiter. Not used by recorded acceptance evidence.
constexpr const char* HandoffPolicy = "qnx_wake_handoff_v1";
constexpr int ControlMilliseconds = 3000;
enum class Kind : unsigned { Arrival = 1, Done, Observation, Grant };
enum class Event : unsigned { None, Published, Boundary, Consumed };
enum class Point : unsigned {
    None, OldActive, RequestBoundary, InstallSession, Ready, ActivationComplete,
    ForwardRead, FirstCommit, Capture, Captured, DuringHandshake,
    BeforeEntry, EntryObtained, RollbackComplete,
    CoidArm, CoidReceive, CoidCleanup, CoidReconnect,
    NotifyWrite, NotifyRead, NotifyArm, NotifyWait
};

inline const char* point_name(Point point) {
    switch (point) {
    case Point::OldActive: return "gateway.old.active";
    case Point::RequestBoundary: return "activation.request_boundary";
    case Point::InstallSession: return "activation.install_session";
    case Point::Ready: return "activation.ready";
    case Point::ActivationComplete: return "activation.complete";
    case Point::ForwardRead: return "forwarder.before_read";
    case Point::FirstCommit: return "publisher.before_first_commit";
    case Point::Capture: return "publisher.before_capture";
    case Point::Captured: return "publisher.boundary_captured";
    case Point::DuringHandshake: return "publisher.committed_during_handshake";
    case Point::BeforeEntry: return "proxy.before_entry";
    case Point::EntryObtained: return "proxy.entry_obtained";
    case Point::RollbackComplete: return "proxy.rollback_complete";
    case Point::CoidArm: return "notification.arm";
    case Point::CoidReceive: return "notification.before_receive";
    case Point::CoidCleanup: return "notification.before_cleanup";
    case Point::CoidReconnect: return "reconnector.before_replace";
    case Point::NotifyWrite: return "imu_publisher.before_write";
    case Point::NotifyRead: return "imu_reader.before_read";
    case Point::NotifyArm: return "imu_reader.before_arm";
    case Point::NotifyWait: return "imu_reader.before_wait";
    default: return "none";
    }
}

struct Frame {
    unsigned version = ProtocolVersion;
    Kind kind = Kind::Arrival;
    unsigned actor = 0;
    Point point = Point::None;
    std::uint64_t trial = 0, incarnation = 1, occurrence = 0;
    Event event = Event::None;
    unsigned reserved = 0;
    std::uint64_t session = 0, source = 0, sequence = 0;
    std::int64_t value = 0;
    unsigned health = 0;
    unsigned padding = 0;
};

inline void require(bool condition, const char* error) {
    if (!condition) throw std::runtime_error(error);
}

inline int remaining_ms(Clock::time_point deadline) {
    auto remaining = std::chrono::duration_cast<std::chrono::milliseconds>(deadline - Clock::now()).count();
    require(remaining > 0, "control_timeout");
    return static_cast<int>(remaining > 3000 ? 3000 : remaining);
}

#ifdef __QNXNTO__
using ReceiveHandle = rcvid_t;
static_assert(sizeof(ReceiveHandle) == 8, "QNX 8 requires full-width receive IDs");
constexpr const char* Platform = "qnx";
constexpr const char* ControlTransport = "qnx-msgsend";
#else
using ReceiveHandle = int;
constexpr const char* Platform = "posix-process";
constexpr const char* ControlTransport = "unix-seqpacket";
#endif

struct Received { Frame frame; ReceiveHandle handle; int endpoint; pid_t pid; };

class Server {
    std::array<int, 4> endpoints_{{-1, -1, -1, -1}};
    std::array<int, 4> children_{{-1, -1, -1, -1}};
    int channel_ = -1;
public:
    Server() {
#ifdef __QNXNTO__
        // Public to this trial's worker processes; deliberately no UNBLOCK flag.
        channel_ = ChannelCreate(0);
        require(channel_ != -1, "control_channel_unavailable_check_public_channel_ability");
#endif
    }
    Server(const Server&) = delete;
    ~Server() {
#ifdef __QNXNTO__
        if (channel_ != -1) ChannelDestroy(channel_);
#endif
        for (unsigned i = 0; i < 4; ++i) retire(i);
    }
    int channel() const { return channel_; }
    int child_fd(unsigned actor) const { return children_.at(actor); }
    void adopt_probe_endpoint(int descriptor) { endpoints_[0] = descriptor; }
    void prepare(unsigned actor) {
        retire(actor);
#ifndef __QNXNTO__
        int pair[2];
        require(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, pair) == 0, "control_socket_failed");
        endpoints_.at(actor) = pair[0]; children_.at(actor) = pair[1];
        require(fcntl(pair[0], F_SETFD, FD_CLOEXEC) == 0 &&
                fcntl(pair[1], F_SETFD, FD_CLOEXEC) == 0, "control_cloexec_failed");
#endif
    }
    void spawned(unsigned actor) {
        if (children_.at(actor) != -1) close(children_[actor]);
        children_[actor] = -1;
    }
    void retire(unsigned actor) {
        if (endpoints_.at(actor) != -1) close(endpoints_[actor]);
        if (children_.at(actor) != -1) close(children_[actor]);
        endpoints_[actor] = children_[actor] = -1;
    }
    Received receive(Clock::time_point deadline) {
        Received received{};
#ifdef __QNXNTO__
        std::uint64_t timeout = static_cast<std::uint64_t>(remaining_ms(deadline)) * 1000000;
        require(TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, nullptr, &timeout, nullptr) == 0,
                "control_timer_failed");
        struct _msg_info info;
        received.handle = MsgReceive(channel_, &received.frame, sizeof(Frame), &info);
        if (received.handle == -1)
            throw std::runtime_error(errno == ETIMEDOUT ? "control_receive_timeout" : "control_receive_failed");
        require(received.handle > 0, "unsupported_control_pulse");
        if (static_cast<std::size_t>(info.msglen) != sizeof(Frame) ||
                static_cast<std::size_t>(info.srcmsglen) != sizeof(Frame)) {
            MsgError(received.handle, EINVAL);
            throw std::runtime_error("control_message_size_mismatch");
        }
        received.endpoint = static_cast<int>(received.frame.actor);
        received.pid = info.pid;
#else
        std::array<pollfd, 4> descriptors{};
        for (unsigned i = 0; i < 4; ++i) descriptors[i] = {endpoints_[i], POLLIN, 0};
        int ready = poll(descriptors.data(), descriptors.size(), remaining_ms(deadline));
        require(ready > 0, "control_timeout_or_interruption");
        for (unsigned i = 0; i < 4; ++i) {
            if (!descriptors[i].revents) continue;
            received.handle = endpoints_[i]; received.endpoint = static_cast<int>(i);
            auto size = recv(received.handle, &received.frame, sizeof(Frame), MSG_TRUNC);
            require(size == sizeof(Frame), "control_peer_closed_or_bad_frame");
            break;
        }
#endif
        return received;
    }
    void reply(const Received& received) {
        Frame grant = received.frame;
        grant.kind = Kind::Grant;
#ifdef __QNXNTO__
        // Includes ESRCH after a sender timeout: fail the trial, never retry rcvid.
        require(MsgReply(received.handle, 0, &grant, sizeof(grant)) == 0, "control_reply_failed");
#else
        require(send(received.handle, &grant, sizeof(grant), MSG_NOSIGNAL) == sizeof(grant),
                "control_reply_failed");
#endif
    }
};

class Client {
    int connection_;
    int timeout_ms_;
    Frame identity_;
public:
    Client(const Client&) = delete;
    Client& operator=(const Client&) = delete;
    Client(unsigned actor, std::uint64_t trial, std::uint64_t incarnation, int fd, pid_t server, int channel,
           int timeout_ms = ControlMilliseconds) : connection_(fd), timeout_ms_(timeout_ms) {
        identity_.actor = actor; identity_.trial = trial; identity_.incarnation = incarnation;
#ifdef __QNXNTO__
        connection_ = ConnectAttach(0, server, channel, _NTO_SIDE_CHANNEL, 0);
        require(connection_ != -1, "control_attach_failed");
#else
        (void)server; (void)channel;
        require(connection_ >= 0, "control_descriptor_missing");
#endif
    }
    ~Client() {
#ifdef __QNXNTO__
        ConnectDetach(connection_);
#else
        close(connection_);
#endif
    }
    void exchange(Kind kind, Point point = Point::None, Frame data = {}) {
        data.version = ProtocolVersion; data.kind = kind; data.point = point;
        data.actor = identity_.actor; data.trial = identity_.trial;
        data.incarnation = identity_.incarnation; data.occurrence = identity_.occurrence++;
        Frame grant{};
#ifdef __QNXNTO__
        std::uint64_t timeout = static_cast<std::uint64_t>(timeout_ms_) * 1000000;
        require(TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY,
                             nullptr, &timeout, nullptr) == 0, "control_timer_failed");
        int status = MsgSend(connection_, &data, sizeof(data), &grant, sizeof(grant));
        if (status == -1) throw std::runtime_error("control_send_failed_errno_" + std::to_string(errno));
        require(status == 0, "unexpected_control_reply_status");
#else
        if (send(connection_, &data, sizeof(data), MSG_NOSIGNAL) != sizeof(data))
            throw std::runtime_error("control_send_failed_errno_" + std::to_string(errno));
        pollfd descriptor{connection_, POLLIN, 0};
        require(poll(&descriptor, 1, timeout_ms_) > 0, "control_send_timeout");
        require(recv(connection_, &grant, sizeof(grant), MSG_TRUNC) == sizeof(grant), "control_reply_missing");
#endif
        require(grant.version == ProtocolVersion && grant.kind == Kind::Grant && grant.actor == data.actor &&
                grant.trial == data.trial && grant.incarnation == data.incarnation &&
                grant.occurrence == data.occurrence, "control_identity_mismatch");
    }
    void arrive(Point point, Frame data = {}) { exchange(Kind::Arrival, point, data); }
    void observe(Frame data) { exchange(Kind::Observation, Point::None, data); }
    void done() { exchange(Kind::Done); }
};
}  // namespace interleave::process
