#include "checkpoint.h"

#include <errno.h>
#include <sys/neutrino.h>
#include <time.h>

int interleave_checkpoint(int coid, const interleave_arrival *arrival, uint64_t timeout_ns) {
    interleave_grant grant = {0};
    if (!arrival || arrival->version != INTERLEAVE_CONTROL_VERSION || timeout_ns == 0) {
        errno = EINVAL;
        return -1;
    }
    if (TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY,
                     NULL, &timeout_ns, NULL) == -1)
        return -1;
    if (MsgSend(coid, arrival, sizeof(*arrival), &grant, sizeof(grant)) == -1)
        return -1;
    if (grant.version != INTERLEAVE_CONTROL_VERSION || !grant.granted ||
        grant.trial != arrival->trial || grant.incarnation != arrival->incarnation ||
        grant.occurrence != arrival->occurrence) {
        errno = EPROTO;
        return -1;
    }
    return 0;
}

