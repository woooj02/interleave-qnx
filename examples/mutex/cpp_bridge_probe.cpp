/* Internal conformance test: original QNX libc++ behavior and exception cleanup. */
#include "code_scope.h"
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <dlfcn.h>
#include <mutex>
#include <system_error>
static unsigned depth;
extern "C" im_cpp_token im_cpp_enter(const void*,void*) {
    im_cpp_token old{depth,0};++depth;return old;
}
extern "C" void im_cpp_leave(im_cpp_token old) {depth=old.origin;}
extern "C" void* im_cpp_lookup(const char* name) {
    void* result=dlsym(RTLD_NEXT,name);
    if(!result)std::_Exit(2);
    return result;
}
int main() {
    std::mutex mutex;
    mutex.lock();
    if(depth || mutex.try_lock())return 3;
    bool rejected=false;
    try {mutex.lock();}
    catch(const std::system_error& error) {rejected=error.code().value()==EDEADLK;}
    if(!rejected || depth)return 4;
    mutex.unlock();
    std::recursive_mutex recursive;
    recursive.lock();recursive.lock();
    if(!recursive.try_lock() || depth)return 5;
    recursive.unlock();recursive.unlock();recursive.unlock();
    if(depth)return 6;
    std::puts("{\"forwarding\":true,\"exception_scope_restored\":true}");
    return 0;
}
