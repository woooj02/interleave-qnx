#include <interleave/harness.hpp>
#include "score/mw/com/impl/bindings/lola/rollback_synchronization.h"
#include <exception>
#include <mutex>
#include <thread>

// This adapter owns its callers and reduced transaction-log representation.
// The registry implementation itself is the unchanged, hash-pinned upstream.
void interleave_worker(const interleave::process::WorkerConfig& config,
                       interleave::process::SharedState& state) {
    using namespace interleave::process;
    using namespace score::mw::com::impl::lola;
    require(config.role == "registry", "unsupported_client_role");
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
#ifdef INTERLEAVE_REPAIRED
            auto& entry = synchronization.GetEntry(instance);
#else
            auto [mutex, existed] = synchronization.GetMutex(instance);
#endif
            client.arrive(Point::EntryObtained);
            {
#ifdef INTERLEAVE_REPAIRED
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
        } catch (...) {
            std::lock_guard<std::mutex> lock(error_mutex);
            failure = std::current_exception();
        }
    };
    std::thread first([&] { caller(0); }), second([&] { caller(1); });
    first.join(); second.join();
    if (failure) std::rethrow_exception(failure);
    Lock lock(state);
    state.preparations = preparations;
    state.remaining_logs = static_cast<unsigned>(active[0]) + static_cast<unsigned>(active[1]);
}
