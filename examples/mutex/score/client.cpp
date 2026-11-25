/* A reduced component test using the upstream API and an ordinary exit-code
 * assertion. It has no Interleave headers, callbacks, checkpoints or state ABI.
 * The small ID/assert adapters replace dependencies, not synchronization logic. */
#include "score/mw/com/impl/bindings/lola/rollback_synchronization.h"
#include <array>
#include <atomic>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <mutex>
#include <thread>
int run_once(bool print) {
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
    if(print)std::cout<<"preparations="<<preparations<<" remaining_logs="<<remaining<<"\n";
    if(error.load())return 43;        // Unexpected execution error: inconclusive.
    if(preparations!=1)return 44;     // Unique test predicate: preparation count.
    if(remaining)return 42;           // Unique test predicate: rollback incomplete.
    return 0;
}

int main(int argc,char** argv) {
    if(argc==1)return run_once(true);
    if(argc!=3 || std::strcmp(argv[1],"--repeat"))return 64;
    char* end=nullptr;long runs=std::strtol(argv[2],&end,10);
    if(!*argv[2] || *end || runs<1 || runs>10000)return 64;
    unsigned stale=0,preparation=0,errors=0,first=0;int first_code=0;
    auto began=std::chrono::steady_clock::now();
    for(long i=1;i<=runs;++i) {
        int code=run_once(false);
        if(code==42)++stale;else if(code==44)++preparation;else if(code)++errors;
        if(code && !first) {first=unsigned(i);first_code=code;}
    }
    std::cout<<"{\"method\":\"ordinary-os-scheduling\",\"runs\":"<<runs
             <<",\"rollback_failures\":"<<stale<<",\"preparation_failures\":"<<preparation
             <<",\"execution_errors\":"<<errors<<",\"first_nonzero_trial\":"<<first
             <<",\"elapsed_seconds\":"<<std::chrono::duration<double>(std::chrono::steady_clock::now()-began).count()<<"}\n";
    return errors?43:first_code;
}
