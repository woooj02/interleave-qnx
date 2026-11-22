#ifndef INTERLEAVE_CHECKPOINT_H
#define INTERLEAVE_CHECKPOINT_H

#include <stdint.h>

#define INTERLEAVE_CONTROL_VERSION 1u

typedef struct {
    uint32_t version;
    uint32_t actor;
    uint64_t trial;
    uint64_t incarnation;
    uint64_t occurrence;
} interleave_arrival;

typedef struct {
    uint32_t version;
    uint32_t granted;
    uint64_t trial;
    uint64_t incarnation;
    uint64_t occurrence;
} interleave_grant;

/* Dedicated control channel: checkpoint waiting is not application blocking. */
int interleave_checkpoint(int coid, const interleave_arrival *arrival, uint64_t timeout_ns);

#endif

