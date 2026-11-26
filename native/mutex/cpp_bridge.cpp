/* Forward libc++'s public mutex methods without changing their implementation
 * or object layout. RAII restores caller provenance if the original throws. */
#include "code_scope.h"
#include <atomic>
#include <mutex>
#ifndef _LIBCPP_VERSION
#error "The optional C++ bridge targets QNX SDP 8's libc++ ABI"
#endif
#define IM_STRING_1(x) #x
#define IM_STRING(x) IM_STRING_1(x)
#define IM_CPP_PREFIX "_ZNSt3" IM_STRING(_LIBCPP_ABI_NAMESPACE)
namespace {
struct Scope {
    im_cpp_token previous;
    Scope(const void* caller,void* mutex):previous(im_cpp_enter(caller,mutex)){}
    ~Scope() noexcept {im_cpp_leave(previous);}
};
template<class Function> Function original(std::atomic<void*>& cache,const char* symbol) {
    void* value=cache.load(std::memory_order_acquire);
    if(!value) {value=im_cpp_lookup(symbol);cache.store(value,std::memory_order_release);}
    return reinterpret_cast<Function>(value);
}
std::atomic<void*> lock_mutex{nullptr},try_mutex{nullptr},unlock_mutex{nullptr},
                   lock_recursive{nullptr},try_recursive{nullptr},unlock_recursive{nullptr};
}
_LIBCPP_BEGIN_NAMESPACE_STD
void mutex::lock() {
    Scope scope(__builtin_return_address(0),native_handle());
    original<void(*)(mutex*)>(lock_mutex,IM_CPP_PREFIX "5mutex4lockEv")(this);
}
bool mutex::try_lock() noexcept {
    Scope scope(__builtin_return_address(0),native_handle());
    return original<bool(*)(mutex*)>(try_mutex,IM_CPP_PREFIX "5mutex8try_lockEv")(this);
}
void mutex::unlock() noexcept {
    Scope scope(__builtin_return_address(0),native_handle());
    original<void(*)(mutex*)>(unlock_mutex,IM_CPP_PREFIX "5mutex6unlockEv")(this);
}
void recursive_mutex::lock() {
    Scope scope(__builtin_return_address(0),native_handle());
    original<void(*)(recursive_mutex*)>(lock_recursive,IM_CPP_PREFIX "15recursive_mutex4lockEv")(this);
}
bool recursive_mutex::try_lock() noexcept {
    Scope scope(__builtin_return_address(0),native_handle());
    return original<bool(*)(recursive_mutex*)>(try_recursive,IM_CPP_PREFIX "15recursive_mutex8try_lockEv")(this);
}
void recursive_mutex::unlock() noexcept {
    Scope scope(__builtin_return_address(0),native_handle());
    original<void(*)(recursive_mutex*)>(unlock_recursive,IM_CPP_PREFIX "15recursive_mutex6unlockEv")(this);
}
_LIBCPP_END_NAMESPACE_STD
