#ifndef INTERLEAVE_MUTEX_WIRE_H
#define INTERLEAVE_MUTEX_WIRE_H
#include <stdint.h>

#define IM_VERSION 4u
#define IM_STARTUP_POLICY "workers_after_main_join_v1"
#define IM_SCOPE_POLICY "application_objects_excluding_static_runtime_v1"
#define IM_WORKERS 8u
#define IM_MAIN UINT32_MAX
enum im_kind { IM_HELLO=1, IM_START, IM_REQUEST, IM_ACK, IM_DONE, IM_UNSUPPORTED, IM_MAIN_READY };
enum im_operation { IM_LOCK=1, IM_TRY, IM_UNLOCK, IM_INIT, IM_DESTROY };
/* A kind is recursive (0), error-checking (1), or normal (2). */
typedef struct {
    uint32_t version, kind, actor, operation;
    uint64_t nonce, tid, sequence, occurrence, address;
    uint32_t mutex_kind, initial_owner;
    int32_t result;
    uint32_t reserved;
} im_frame;
typedef struct { im_frame identity; uint32_t allowed, reserved; } im_reply;
#endif
