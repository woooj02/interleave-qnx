#ifndef INTERLEAVE_CODE_SCOPE_H
#define INTERLEAVE_CODE_SCOPE_H
#include <stdint.h>
#include <stddef.h>
#ifdef __cplusplus
extern "C" {
#endif
enum { IM_SCOPE_UNKNOWN=0, IM_SCOPE_RUNTIME=1, IM_SCOPE_APPLICATION=2 };
int im_scope_initialize(const char* executable);
int im_scope_kind(const void* caller);
const char* im_scope_name(const void* caller);
uintptr_t im_scope_offset(const void* caller);
typedef struct { unsigned origin; uintptr_t mutex; } im_cpp_token;
im_cpp_token im_cpp_enter(const void* caller,void* mutex);
void im_cpp_leave(im_cpp_token previous);
void* im_cpp_lookup(const char* symbol);
#ifdef __cplusplus
}
#endif
#endif
