#ifndef INTERLEAVE_CODE_SCOPE_H
#define INTERLEAVE_CODE_SCOPE_H
#include <stdint.h>
#include <stddef.h>
enum { IM_SCOPE_UNKNOWN=0, IM_SCOPE_RUNTIME=1, IM_SCOPE_APPLICATION=2 };
int im_scope_initialize(const char* executable);
int im_scope_kind(const void* caller);
const char* im_scope_name(const void* caller);
uintptr_t im_scope_offset(const void* caller);
int im_scope_runtime_storage(const void* object,size_t size);
#endif
