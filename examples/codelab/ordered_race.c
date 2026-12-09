/*
 * Codelab: reproduce a race on purpose with QNX message passing.
 *
 * Two worker threads each add 1 to a shared balance with an unprotected
 * read-modify-write. Before each step, a worker sends a QNX message to the
 * coordinator (main) and stays blocked until main replies. Main replies in the
 * order given on the command line, so the outcome is the same on every run.
 *
 *   ./ordered_race AABB   worker A runs both steps, then B    -> balance 2
 *   ./ordered_race ABAB   both read 0 before either writes   -> balance 1 (lost update)
 *
 * Build with -DFIXED to make each update one step (no pause between the read
 * and the write); every order then ends with balance 2.
 *
 * Licence: MIT (see the repository LICENSE).
 */
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <time.h>

#define WORKERS 2
#ifdef FIXED
#define STEPS 1 /* one pause per worker: before the whole update */
#else
#define STEPS 2 /* two pauses per worker: before the read, before the write */
#endif

struct arrival {      /* what a worker sends when it reaches a checkpoint */
    int worker;       /* 0 = A, 1 = B */
    int step;         /* 0 = before read, 1 = before write, DONE = finished */
};
#define DONE (-1)

struct grant {        /* what the coordinator replies */
    int go;
};

static int channel_id;     /* the coordinator's channel */
static int balance;        /* the shared data with the race */

/* Block in MsgSend until the coordinator replies. This is the pause button. */
static void checkpoint(int coid, int worker, int step) {
    struct arrival msg = {worker, step};
    struct grant reply;
    if (MsgSend(coid, &msg, sizeof msg, &reply, sizeof reply) == -1 || !reply.go) {
        perror("MsgSend");
        exit(2);
    }
}

static void *worker(void *arg) {
    int id = (int)(intptr_t)arg;
    /* Each thread opens its own connection to the coordinator's channel. */
    int coid = ConnectAttach(0, 0, channel_id, _NTO_SIDE_CHANNEL, 0);
    if (coid == -1) {
        perror("ConnectAttach");
        exit(2);
    }
#ifdef FIXED
    checkpoint(coid, id, 0);
    balance = balance + 1;          /* read and write with no pause between */
#else
    checkpoint(coid, id, 0);
    int seen = balance;             /* read */
    checkpoint(coid, id, 1);
    balance = seen + 1;             /* write what we read, plus one */
#endif
    checkpoint(coid, id, DONE);     /* tell the coordinator this worker is finished */
    ConnectDetach(coid);
    return NULL;
}

static int waiting[WORKERS]; /* rcvid of each worker blocked at a checkpoint, 0 if none */
static int finished[WORKERS];

/* Receive arrivals until worker `who` is waiting or finished. Others that
 * arrive meanwhile stay blocked until their turn. */
static int settle(int who) {
    while (waiting[who] == 0 && !finished[who]) {
        struct arrival msg;
        uint64_t timeout = 2000000000ull; /* 2 s: a stuck worker is an error, not a hang */
        TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, NULL, &timeout, NULL);
        int rcvid = MsgReceive(channel_id, &msg, sizeof msg, NULL);
        if (rcvid == -1) {
            perror("MsgReceive");
            return -1;
        }
        if (rcvid == 0 || msg.worker < 0 || msg.worker >= WORKERS) /* pulse or bad sender */
            continue;
        if (msg.step == DONE) {          /* nothing to hold: let it exit */
            struct grant go = {1};
            MsgReply(rcvid, 0, &go, sizeof go);
            finished[msg.worker] = 1;
            printf("  %c finished\n", 'A' + msg.worker);
            continue;
        }
        waiting[msg.worker] = rcvid;
        printf("  %c is waiting before step %d\n", 'A' + msg.worker, msg.step);
    }
    return 0;
}

int main(int argc, char **argv) {
    const char *order = argc > 1 ? argv[1] : (STEPS == 2 ? "AABB" : "AB");
    size_t length = strlen(order);
    int counts[WORKERS] = {0};
    for (size_t i = 0; i < length; ++i) {
        if (order[i] != 'A' && order[i] != 'B') {
            fprintf(stderr, "order may contain only A and B\n");
            return 64;
        }
        counts[order[i] - 'A']++;
    }
    if (counts[0] != STEPS || counts[1] != STEPS) {
        fprintf(stderr, "order must name each worker %d times\n", STEPS);
        return 64;
    }

    channel_id = ChannelCreate(0);
    if (channel_id == -1) {
        perror("ChannelCreate");
        return 2;
    }
    pthread_t threads[WORKERS];
    for (int i = 0; i < WORKERS; ++i)
        pthread_create(&threads[i], NULL, worker, (void *)(intptr_t)i);

    for (size_t i = 0; i < length; ++i) {
        int who = order[i] - 'A';
        if (settle(who) != 0 || finished[who])
            return 2;
        struct grant go = {1};
        printf("grant %c\n", order[i]);
        MsgReply(waiting[who], 0, &go, sizeof go);
        waiting[who] = 0;
        /* Only one worker runs at a time: wait until it pauses again or ends. */
        if (settle(who) != 0)
            return 2;
    }
    for (int i = 0; i < WORKERS; ++i)
        pthread_join(threads[i], NULL);
    ChannelDestroy(channel_id);

    printf("order %s -> balance %d (%s)\n", order, balance,
           balance == WORKERS ? "correct" : "LOST UPDATE");
    return balance == WORKERS ? 0 : 1;
}
