/* QNX resource-manager notification case.
 *
 * imu-resmgr is an ordinary single-threaded QNX resource manager (dispatch + iofunc) that serves one IMU
 * reading at a per-trial path under /dev. It implements read, write and ionotify, and delivers the client's
 * own registered pulse through iofunc_notify_trigger when a reading arrives for an armed client. It is not
 * an Interleave actor: it never waits at a checkpoint and serves every message as it arrives.
 *
 * imu-publisher (actor 0) writes one reading. imu-reader (actor 1) does a non-blocking read and, if nothing
 * is there, arms _NOTIFY_ACTION_POLLARM for input and waits for the pulse.
 *
 * Faulty: io_notify arms without reporting input that is already waiting. If the reading lands between the
 * reader's empty read and its arm request, nothing is reported ready and no later write will trigger a
 * pulse, so the reader would wait indefinitely. Repaired: io_notify reports _NOTIFY_COND_INPUT when an
 * unread reading exists, so POLLARM returns ready instead of arming. */
#include <sys/iofunc.h>   // before dispatch.h: handlers take iofunc_ocb_t
#include <sys/dispatch.h>
#include "harness.hpp"
#include "build_metadata.hpp"
#include <cerrno>
#include <fcntl.h>
#include <string>
#include <sys/neutrino.h>
#include <unistd.h>

using namespace interleave::process;
namespace {
#ifdef FIXED_REVISION
constexpr bool Fixed = true;
#else
constexpr bool Fixed = false;
#endif

enum Outcome : unsigned { NoOutcome, ReadFirst, ReadyOnArm, Pulse, Lost };
constexpr int ReadingPulse = _PULSE_CODE_MINAVAIL + 3;
struct Reading { std::uint64_t sequence; std::int64_t value; };

std::string device(const WorkerConfig& config) {
    return "/dev/interleave-imu-" + std::to_string(config.server) + "-" + std::to_string(config.trial);
}

// Resource-manager state. One manager per process, served by one dispatch thread.
SharedState* shared = nullptr;
iofunc_notify_t notify_lists[3];
Reading latest{};
bool unread = false;

int io_write(resmgr_context_t* ctp, io_write_t* msg, iofunc_ocb_t* ocb) {
    int status = iofunc_write_verify(ctp, msg, ocb, nullptr);
    if (status != EOK) return status;
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE) return ENOSYS;
    if (_IO_WRITE_GET_NBYTES(msg) != sizeof(Reading)) return EINVAL;
    Reading reading{};
    if (resmgr_msgget(ctp, &reading, sizeof(reading), sizeof(msg->i)) != static_cast<ssize_t>(sizeof(reading))) return EIO;
    const bool transition = !unread;  // empty -> data available
    latest = reading; unread = true;
    // Count a pulse only when a client is armed; the trigger consumes those arms.
    const bool armed = notify_lists[IOFUNC_NOTIFY_INPUT].list != nullptr;
    if (IOFUNC_NOTIFY_INPUT_CHECK(notify_lists, 1, transition)) iofunc_notify_trigger(notify_lists, 1, IOFUNC_NOTIFY_INPUT);
    {
        Lock lock(*shared);
        ++shared->notify_writes; shared->notify_triggers += armed && transition; shared->notify_unread = 1;
    }
    _IO_SET_WRITE_NBYTES(ctp, sizeof(reading));
    return EOK;
}

int io_read(resmgr_context_t* ctp, io_read_t* msg, iofunc_ocb_t* ocb) {
    int status = iofunc_read_verify(ctp, msg, ocb, nullptr);
    if (status != EOK) return status;
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE) return ENOSYS;
    if (_IO_READ_GET_NBYTES(msg) < sizeof(Reading)) return EINVAL;
    if (!unread) {  // This device never blocks a reader: clients use ionotify.
        Lock lock(*shared);
        ++shared->notify_eagain_reads;
        return EAGAIN;
    }
    static Reading reply;
    reply = latest; unread = false;
    { Lock lock(*shared); shared->notify_unread = 0; }
    MsgReply(ctp->rcvid, sizeof(reply), &reply, sizeof(reply));
    return _RESMGR_NOREPLY;
}

int io_notify(resmgr_context_t* ctp, io_notify_t* msg, iofunc_ocb_t*) {
    int trig = _NOTIFY_COND_OUTPUT;           // writers are never blocked
    if (Fixed && unread) trig |= _NOTIFY_COND_INPUT;  // faulty: omits the waiting-input check
    {
        Lock lock(*shared);
        ++shared->notify_arm_requests;
        shared->notify_arm_samples = shared->notify_writes;
        shared->notify_arm_ready = (trig & _NOTIFY_COND_INPUT) != 0;
    }
    return iofunc_notify(ctp, msg, notify_lists, trig, nullptr, nullptr);
}

int io_close_ocb(resmgr_context_t* ctp, void* reserved, iofunc_ocb_t* ocb) {
    iofunc_notify_remove(ctp, notify_lists);
    return iofunc_close_ocb_default(ctp, reserved, ocb);
}

void manager(const WorkerConfig& config, SharedState& state) {
    shared = &state;
    dispatch_t* dispatch = dispatch_create();
    require(dispatch != nullptr, "resmgr_dispatch_failed");
    resmgr_attr_t attributes{};
    attributes.nparts_max = 1; attributes.msg_max_size = 2048;
    resmgr_connect_funcs_t connect;
    resmgr_io_funcs_t io;
    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &connect, _RESMGR_IO_NFUNCS, &io);
    io.read = io_read; io.write = io_write; io.notify = io_notify; io.close_ocb = io_close_ocb;
    static iofunc_attr_t attr;
    iofunc_attr_init(&attr, S_IFCHR | 0666, nullptr, nullptr);
    const std::string path = device(config);
    int id = resmgr_attach(dispatch, &attributes, path.c_str(), _FTYPE_ANY, 0, &connect, &io, &attr);
    require(id != -1, "resmgr_attach_failed");
    dispatch_context_t* context = dispatch_context_alloc(dispatch);
    require(context != nullptr, "resmgr_context_failed");
    timespec tick{0, 100000000};
    require(dispatch_timeout(dispatch, &tick) == 0, "resmgr_timeout_failed");
    { Lock lock(state); state.notify_ready = 1; pthread_cond_broadcast(&state.changed); }
    for (;;) {
        dispatch_context_t* received = dispatch_block(context);
        if (received) { context = received; dispatch_handler(context); }
        else require(errno == ETIMEDOUT || errno == EINTR, "resmgr_receive_failed");
        Lock lock(state);
        if (state.worker_release) break;
    }
    require(resmgr_detach(dispatch, id, _RESMGR_DETACH_ALL) == 0, "resmgr_detach_failed");
    dispatch_context_free(context);
    dispatch_destroy(dispatch);
}

void publisher(const WorkerConfig& config, SharedState& state) {
    int fd = open(device(config).c_str(), O_WRONLY);
    require(fd >= 0, "publisher_open_failed");
    const Reading reading{1, 4200};
    { Lock lock(state); state.notify_published_sequence = reading.sequence; state.notify_published_value = reading.value; }
    auto client = config.client(0);
    client.arrive(Point::NotifyWrite);
    require(write(fd, &reading, sizeof(reading)) == static_cast<ssize_t>(sizeof(reading)), "publisher_write_failed");
    client.done();
    close(fd);
}

void reader(const WorkerConfig& config, SharedState& state) {
    int fd = open(device(config).c_str(), O_RDONLY | O_NONBLOCK);
    require(fd >= 0, "reader_open_failed");
    int channel = ChannelCreate(0);
    require(channel >= 0, "reader_channel_failed");
    int self = ConnectAttach(0, 0, channel, _NTO_SIDE_CHANNEL, 0);
    require(self >= 0, "reader_connection_failed");
    sigevent event;
    SIGEV_PULSE_INIT(&event, self, SIGEV_PULSE_PRIO_INHERIT, ReadingPulse, 0);
    require(MsgRegisterEvent(&event, fd) == 0, "reader_event_registration_failed");
    auto client = config.client(1);
    Reading reading{};
    unsigned outcome = NoOutcome, pulse_seen = 0;
    client.arrive(Point::NotifyRead);
    if (read(fd, &reading, sizeof(reading)) == static_cast<ssize_t>(sizeof(reading))) {
        outcome = ReadFirst;
    } else {
        require(errno == EAGAIN, "reader_read_failed");
        client.arrive(Point::NotifyArm);
        int ready = ionotify(fd, _NOTIFY_ACTION_POLLARM, _NOTIFY_COND_INPUT, &event);
        require(ready != -1, "reader_arm_failed");
        if (ready & _NOTIFY_COND_INPUT) {
            require(read(fd, &reading, sizeof(reading)) == static_cast<ssize_t>(sizeof(reading)), "reader_ready_read_failed");
            outcome = ReadyOnArm;
        } else {
            // Granted only after a pulse was sent or after the publisher finished. With no write left,
            // an empty channel here is a wait that would never end; poll it instead of blocking.
            client.arrive(Point::NotifyWait);
            struct _pulse pulse{};
            std::uint64_t immediately = 0;
            require(TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, nullptr, &immediately, nullptr) == 0,
                    "reader_timer_failed");
            if (MsgReceivePulse(channel, &pulse, sizeof(pulse), nullptr) == 0) {
                require(pulse.code == ReadingPulse, "reader_unexpected_pulse");
                pulse_seen = 1;
                require(read(fd, &reading, sizeof(reading)) == static_cast<ssize_t>(sizeof(reading)), "reader_pulse_read_failed");
                outcome = Pulse;
            } else {
                require(errno == ETIMEDOUT, "reader_receive_failed");
                outcome = Lost;
            }
        }
    }
    {
        Lock lock(state);
        state.notify_outcome = outcome; state.notify_pulse_seen = pulse_seen;
        state.notify_received_sequence = reading.sequence; state.notify_received_value = reading.value;
    }
    client.done();
    close(fd);
    ConnectDetach(self);
    ChannelDestroy(channel);
}

void worker(const WorkerConfig& config, SharedState& state) {
    if (config.role == "imu-resmgr") manager(config, state);
    else if (config.role == "imu-publisher") publisher(config, state);
    else if (config.role == "imu-reader") reader(config, state);
    else throw std::runtime_error("unsupported_notify_role");
}
}  // namespace

int main(int argc, char** argv) {
    const Application application{HarnessApiVersion, "qnx-resmgr-notify", Fixed ? "fixed" : "faulty",
                                  INTERLEAVE_SOURCE_MANIFEST, NotifyProfile, worker};
    return run_application(argc, argv, application);
}
