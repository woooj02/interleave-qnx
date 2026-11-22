#include "checkpoint.h"

#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <sys/neutrino.h>
#include <time.h>
#include <unistd.h>

typedef struct { int channel; unsigned actor; int result; } actor_args;

static void *actor(void *opaque) {
    actor_args *args = opaque;
    const int connection = ConnectAttach(0, getpid(), args->channel, _NTO_SIDE_CHANNEL, 0);
    if (connection == -1) { args->result = 1; return NULL; }
    for (uint64_t occurrence = 0; occurrence < 2; ++occurrence) {
        const interleave_arrival request = {INTERLEAVE_CONTROL_VERSION, args->actor, 1, 1, occurrence};
        if (interleave_checkpoint(connection, &request, UINT64_C(3000000000)) == -1) {
            args->result = 1;
            break;
        }
    }
    if (ConnectDetach(connection) == -1) args->result = 1;
    return NULL;
}

int main(void) {
    /* Same-process probe. No UNBLOCK flag: control-call timeout can release a
       sender independently. Production process isolation is a later milestone. */
    const int channel = ChannelCreate(_NTO_CHF_PRIVATE);
    if (channel == -1) { perror("ChannelCreate"); return 2; }
    actor_args args[2] = {{channel, 0, 0}, {channel, 1, 0}};
    pthread_t threads[2];
    unsigned started = 0;
    for (; started < 2; ++started) {
        int error = pthread_create(&threads[started], NULL, actor, &args[started]);
        if (error != 0) { errno = error; break; }
    }
    int failed = started != 2;
    rcvid_t pending[2] = {0, 0};
    interleave_arrival arrivals[2];
    unsigned grants = 0;
    while (!failed && grants < 4) {
        unsigned wanted = grants < 2 ? 0 : 1;
        while (!pending[wanted] && !failed) {
            interleave_arrival request = {0};
            uint64_t timeout = UINT64_C(4000000000);
            if (TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, NULL, &timeout, NULL) == -1) {
                failed = 1; break;
            }
            struct _msg_info info;
            rcvid_t rcvid = MsgReceive(channel, &request, sizeof(request), &info);
            if (rcvid <= 0) { failed = 1; break; }
            if ((size_t)info.msglen != sizeof(request) || request.version != INTERLEAVE_CONTROL_VERSION ||
                request.actor > 1 || pending[request.actor] != 0 || request.trial != 1 ||
                request.incarnation != 1) {
                (void)MsgError(rcvid, EINVAL);
                failed = 1; break;
            }
            pending[request.actor] = rcvid;
            arrivals[request.actor] = request;
        }
        if (failed) break;
        interleave_arrival request = arrivals[wanted];
        interleave_grant reply = {INTERLEAVE_CONTROL_VERSION, 1, request.trial,
                                 request.incarnation, request.occurrence};
        if (request.occurrence != grants % 2 ||
            MsgReply(pending[wanted], 0, &reply, sizeof(reply)) == -1) {
            failed = 1; break;
        }
        pending[wanted] = 0;
        ++grants;
    }
    /* Destroying the channel releases held senders if the coordinator aborts. */
    if (ChannelDestroy(channel) == -1) failed = 1;
    for (unsigned i = 0; i < started; ++i) {
        if (pthread_join(threads[i], NULL) != 0 || args[i].result) failed = 1;
    }
    printf("{\"platform\":\"qnx\",\"probe\":\"checkpoint\",\"grants\":%u,\"passed\":%s}\n",
           grants, failed ? "false" : "true");
    return failed ? 1 : 0;
}

