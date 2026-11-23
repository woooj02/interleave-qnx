#include "harness.hpp"
#include "build_metadata.hpp"
#include "score/mw/com/impl/bindings/lola/rollback_synchronization.h"
#include <exception>
#include <mutex>
#include <signal.h>
#include <thread>

using namespace interleave::process;
namespace {
#ifdef FIXED_REVISION
constexpr bool Fixed = true;
#else
constexpr bool Fixed = false;
#endif
Frame sample_frame(Event event, Sample sample) {
    Frame frame;
    frame.event = event; frame.source = sample.source; frame.sequence = sample.sequence;
    frame.value = sample.value; frame.session = sample.session;
    return frame;
}

void publisher(const WorkerConfig& config, SharedState& state) {
    auto client = config.client(2);
    {
        Lock lock(state);
        state.publisher_pid = getpid();
        state.ring[state.ring_count++] = {7, 9, 0, 10};
        state.boundary = 9; state.boundary_source = 7; state.boundary_session = 1;
    }
    client.observe(sample_frame(Event::Published, {7, 9, 0, 10}));
    client.observe(sample_frame(Event::Boundary, {7, 9, 1, 0}));
    {
        Lock lock(state);
        state.ring[state.ring_count++] = {7, 10, 0, 20};
    }
    client.arrive(Point::FirstCommit, sample_frame(Event::Published, {7, 10, 0, 20}));
    {
        Lock lock(state);
        state.ring[state.ring_count++] = {7, 11, 0, 40};
    }
    client.arrive(Point::Capture, sample_frame(Event::Published, {7, 11, 0, 40}));
    Frame boundary;
    {
        Lock lock(state);
        if (state.requested_session) {
            state.boundary = state.ring[state.ring_count - 1].sequence;
            state.boundary_source = 7;
            state.boundary_session = state.requested_session;
        }
        boundary = sample_frame(Event::Boundary, {7, state.boundary, state.boundary_session, 0});
    }
    client.arrive(Point::Captured, boundary);
    {
        Lock lock(state);
        state.ring[state.ring_count++] = {7, 12, 0, 80};
    }
    client.arrive(Point::DuringHandshake, sample_frame(Event::Published, {7, 12, 0, 80}));
    {
        Lock lock(state);
        state.replied_session = state.boundary_session;
        state.publisher_done = 1;
    }
    client.done();
}

void gateway(const WorkerConfig& config, SharedState& state) {
    {
        Lock lock(state);
        state.gateway_pid = getpid(); state.gateway_session = config.incarnation;
        state.gateway_source = config.incarnation == 1 ? 7 : 0;
        state.cursor = config.incarnation == 1 ? 10 : 0;
        state.ready = config.incarnation == 1;
    }
    std::exception_ptr failure;
    std::mutex error_mutex;
    auto guarded = [&](auto function) {
        return std::thread([&, function] {
            try { function(); }
            catch (...) { std::lock_guard<std::mutex> lock(error_mutex); failure = std::current_exception(); }
        });
    };
    auto activation = guarded([&] {
        auto client = config.client(0);
        if (config.incarnation == 1) {
            client.arrive(Point::OldActive);
        } else {
            client.arrive(Point::RequestBoundary);
            { Lock lock(state); state.requested_session = config.incarnation; }
            client.arrive(Point::InstallSession);
            {
                Lock lock(state);
                state.gateway_source = state.boundary_source;
                if (Fixed) state.cursor = state.boundary;
                state.ready = 1;
            }
            client.arrive(Point::Ready);
            if (!Fixed) { Lock lock(state); state.cursor = state.boundary; }
            client.arrive(Point::ActivationComplete);
        }
        client.done();
    });
    auto forwarder = guarded([&] {
        auto client = config.client(1);
        while (true) {
            client.arrive(Point::ForwardRead);
            Lock lock(state);
            Sample sample{};
            if (!next_sample(state, sample)) {
                require(state.publisher_done, "forwarder_granted_without_data");
                break;
            }
            state.packet = sample; state.packet_pending = 1; state.packet_acknowledged = 0;
            pthread_cond_broadcast(&state.changed);
            while (!state.packet_acknowledged) lock.wait();
            state.cursor = sample.sequence;
        }
        client.done();
    });
    activation.join(); forwarder.join();
    if (failure) std::rethrow_exception(failure);
}

void consumer(const WorkerConfig& config, SharedState& state) {
    auto client = config.client(3);
    { Lock lock(state); state.consumer_pid = getpid(); state.consumer_ready = 1; }
    client.observe({});
    while (true) {
        Sample sample{};
        unsigned health = 0;
        {
            Lock lock(state);
            while (!state.packet_pending && !state.consumer_shutdown) lock.wait();
            if (!state.packet_pending) break;
            sample = state.packet;
            health = (state.publisher_pid > 0 && kill(state.publisher_pid, 0) == 0 ? 1u : 0u) |
                     (state.gateway_pid > 0 && kill(state.gateway_pid, 0) == 0 ? 2u : 0u) | 4u;
        }
        Frame event = sample_frame(Event::Consumed, sample);
        event.health = health;
        client.observe(event);
        {
            Lock lock(state);
            state.packet_pending = 0; state.packet_acknowledged = 1;
            pthread_cond_broadcast(&state.changed);
        }
    }
    client.done();
}

void registry(const WorkerConfig& config, SharedState& state) {
    using namespace score::mw::com::impl::lola;
    RollbackSynchronization synchronization;
    const SkeletonInstanceIdentifier instance{1, 1};
    std::array<bool, 2> active{{true, true}}, marked{{false, false}};
    unsigned preparations = 0;
    std::exception_ptr failure;
    std::mutex error_mutex;
    auto caller = [&](unsigned actor) {
        try {
            auto client = config.client(actor);
            client.arrive(Point::BeforeEntry);
#ifdef FIXED_REVISION
            auto& entry = synchronization.GetEntry(instance);
#else
            auto [mutex, existed] = synchronization.GetMutex(instance);
#endif
            client.arrive(Point::EntryObtained);
            {
#ifdef FIXED_REVISION
                std::lock_guard<std::mutex> lock(entry.mutex);
                bool prepare = !entry.rollback_prepared;
                entry.rollback_prepared = true;
#else
                std::lock_guard<std::mutex> lock(mutex);
                bool prepare = !existed;
#endif
                if (prepare) { ++preparations; marked = active; }
                for (unsigned i = 0; i < 2; ++i) {
                    if (active[i] && marked[i]) { active[i] = false; marked[i] = false; break; }
                }
            }
            client.arrive(Point::RollbackComplete);
            client.done();
        } catch (...) { std::lock_guard<std::mutex> lock(error_mutex); failure = std::current_exception(); }
    };
    std::thread first([&] { caller(0); }), second([&] { caller(1); });
    first.join(); second.join();
    if (failure) std::rethrow_exception(failure);
    Lock lock(state);
    state.preparations = preparations;
    state.remaining_logs = static_cast<unsigned>(active[0]) + static_cast<unsigned>(active[1]);
}

void run_worker(const WorkerConfig& config, SharedState& state) {
    if (config.role == "publisher") publisher(config, state);
    else if (config.role == "gateway") gateway(config, state);
    else if (config.role == "consumer") consumer(config, state);
    else if (config.role == "registry") registry(config, state);
    else throw std::runtime_error("unsupported_worker_role");
}
}  // namespace

int main(int argc, char** argv) {
    const Application application{HarnessApiVersion, "interleave-built-in",
        Fixed ? "fixed" : "faulty", INTERLEAVE_SOURCE_MANIFEST,
        RegistryProfile | GatewayProfile, run_worker};
    return run_application(argc, argv, application);
}
