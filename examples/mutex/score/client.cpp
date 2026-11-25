/* A reduced component test using the upstream API and an ordinary exit-code
 * assertion. It has no Interleave headers, callbacks, checkpoints or state ABI.
 * The small ID/assert adapters replace dependencies, not synchronization logic. */
#include "score/mw/com/impl/bindings/lola/rollback_synchronization.h"
#include <array>
#include <atomic>
#include <iostream>
#include <mutex>
#include <thread>
int main() {
    using namespace score::mw::com::impl::lola;
    RollbackSynchronization synchronization;
    const SkeletonInstanceIdentifier instance{1,1};
    std::array<bool,2> active{{true,true}},marked{{false,false}};
    unsigned preparations=0;
    std::atomic<bool> error{false};
    auto rollback=[&] {
        try {
#ifdef FIXED_REVISION
            auto& entry=synchronization.GetEntry(instance);
            std::lock_guard<std::mutex> lock(entry.mutex);
            bool prepare=!entry.rollback_prepared;
            entry.rollback_prepared=true;
#else
            auto [mutex,existed]=synchronization.GetMutex(instance);
            std::lock_guard<std::mutex> lock(mutex);
            bool prepare=!existed;
#endif
            if(prepare) {++preparations;marked=active;}
            for(unsigned i=0;i<2;++i) if(active[i] && marked[i]) {active[i]=false;marked[i]=false;break;}
        } catch(...) {error.store(true);}
    };
    std::thread first(rollback),second(rollback);
    first.join();second.join();
    unsigned remaining=unsigned(active[0])+unsigned(active[1]);
    std::cout<<"preparations="<<preparations<<" remaining_logs="<<remaining<<"\n";
    if(error.load())return 43;        // Unexpected execution error: inconclusive.
    if(preparations!=1)return 44;     // Unique test predicate: preparation count.
    if(remaining)return 42;           // Unique test predicate: rollback incomplete.
    return 0;
}
