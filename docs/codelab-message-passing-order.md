# Codelab: reproduce a race every time with QNX message passing

**Duration:** about 30 minutes · **Level:** beginner to QNX, comfortable with C and threads ·
**Target:** QNX 8.0 on QEMU x86_64 (any QNX 8.0 target works)

A race that shows up once in a thousand runs is hard to fix and harder to prove fixed. In this codelab you will
use QNX message passing to choose the order in which two threads run, so the race happens on **every** run, and
then check that the fix holds for **every** order.

## What you'll learn

- How a QNX channel, connection, `MsgSend`, `MsgReceive` and `MsgReply` fit together, and why a reply-blocked
  `MsgSend` makes a pause button.
- How to release threads in an order you pick, and check a fix against every order.

## What you'll need

- QNX SDP 8.0 installed with a free [QNX Everywhere](https://www.qnx.com/getqnx) licence, on Linux or Windows.
- A QNX 8.0 target. This codelab uses the QEMU image from the
  [QNX QEMU guide](https://www.qnx.com/developers/docs/qnxeverywhere/com.qnx.doc.target_images/topic/qsti_qemu/getting_started.html).
- The example source: [`examples/codelab/ordered_race.c`](../examples/codelab/ordered_race.c) (about 150 lines, MIT).

## Step 1: Meet the race

Two threads each add 1 to a shared `balance`, starting at 0:

```c
int seen = balance;     /* read */
balance = seen + 1;     /* write */
```

If thread A finishes before B starts, `balance` ends at 2. If both read 0 before either writes, one update is lost
and `balance` ends at 1. On a quiet machine the bad order is rare, so an ordinary test usually passes.

## Step 2: Make a channel and connect to it

In QNX, a server receives messages on a **channel**; a client sends them through a **connection** to that channel.
Here the server is `main` (the coordinator) and the clients are the worker threads in the same process:

```c
channel_id = ChannelCreate(0);                                     /* in main */
int coid = ConnectAttach(0, 0, channel_id, _NTO_SIDE_CHANNEL, 0);  /* in each worker */
```

`ConnectAttach(0, 0, ...)` means "this node, this process"; `_NTO_SIDE_CHANNEL` keeps the ID out of the fd range.

## Step 3: Turn `MsgSend` into a checkpoint

`MsgSend` is synchronous: the sender is **reply-blocked** until the receiver calls `MsgReply`. The kernel holds the
thread; no sleeps or polling are involved. That makes a perfect checkpoint:

```c
static void checkpoint(int coid, int worker, int step) {
    struct arrival msg = {worker, step};
    struct grant reply;
    if (MsgSend(coid, &msg, sizeof msg, &reply, sizeof reply) == -1 || !reply.go) { perror("MsgSend"); exit(2); }
}
```

Each worker calls `checkpoint` before its read and before its write, then sends a final `DONE` message so the
coordinator knows it has finished:

```c
checkpoint(coid, id, 0);  int seen = balance;
checkpoint(coid, id, 1);  balance = seen + 1;
checkpoint(coid, id, DONE);
```

## Step 4: Write the coordinator

`main` receives arrivals with `MsgReceive`. Its return value, the **rcvid**, names the blocked sender, which stays
blocked until you `MsgReply` to it.

The order is a string such as `ABAB`: each letter lets that worker take one step. After each grant the coordinator
waits until that same worker pauses again (or finishes) before granting the next one, so only one worker runs at a
time and the result can't depend on luck:

```c
for (size_t i = 0; i < length; ++i) {
    int who = order[i] - 'A';
    settle(who);                               /* MsgReceive until `who` is waiting */
    MsgReply(waiting[who], 0, &go, sizeof go); /* release exactly one step */
    waiting[who] = 0;
    settle(who);                               /* wait until it pauses again or ends */
}
```

`settle` stores arrivals from the other worker, replies to `DONE` messages at once, and sets a 2-second
`TimerTimeout` on `MsgReceive`, so a stuck worker becomes an error instead of a hang.

## Step 5: Build for QNX

Load the SDK environment, then cross-compile with `qcc` for x86_64:

```sh
source ~/qnx800/qnxsdp-env.sh
qcc -Vgcc_ntox86_64 -Wall -Wextra -o ordered_race examples/codelab/ordered_race.c
qcc -Vgcc_ntox86_64 -Wall -Wextra -DFIXED -o ordered_race_fixed examples/codelab/ordered_race.c
```

For an AArch64 target such as a Raspberry Pi 5, build with `-Vgcc_ntoaarch64le` (this codelab ran on x86_64 only).

## Step 6: Run it on the target

Create and start the QEMU target by following the QNX QEMU guide; it covers the one-time network setup. Pass
`--ssh-ident` with your public key so you can log in as root. From the image directory, copy both programs and
log in:

```sh
TARGET=$(mkqnximage --getip)
scp ordered_race ordered_race_fixed root@$TARGET:/tmp/
ssh root@$TARGET
```

Any way of reaching your target works: the outputs below were captured on a QNX 8.0.0 x86_64 QEMU guest
reached over SSH through QEMU port forwarding.

On the target, run the safe order and then the racy one:

```sh
uname -a
/tmp/ordered_race AABB
/tmp/ordered_race ABAB
```

Output on a QNX 8.0.0 x86_64 QEMU target:

```text
# uname -a
QNX interleave-target 8.0.0 2026/10/30-09:10:05EDT x86pc x86_64
# /tmp/ordered_race AABB
...
order AABB -> balance 2 (correct)
# /tmp/ordered_race ABAB
  A is waiting before step 0
grant A
  B is waiting before step 0
  A is waiting before step 1
grant B
  B is waiting before step 1
grant A
  A finished
grant B
  B finished
order ABAB -> balance 1 (LOST UPDATE)
```

The indented "waiting" lines show when each thread reached a checkpoint, so where they appear can vary from run
to run. The `grant` lines and the final balance never change: they follow the order you gave. The program exits
with 0 for a correct balance and 1 for a lost update, so you can use it in a script.

`ABAB` loses the update on every run. Try it ten times in a row: the result does not change. That is the point:
the failure is now a test you can keep.

## Step 7: Check the fix against every order

The fixed build does the read and the write in one step, so each worker pauses only once. With two workers and one
step each, there are only two orders, `AB` and `BA`. Check them all:

```sh
for order in AB BA; do /tmp/ordered_race_fixed $order || echo "FAILED: $order"; done
```

Output on the same target (checkpoint lines shortened to `...`):

```text
...
order AB -> balance 2 (correct)
...
order BA -> balance 2 (correct)
```

No `FAILED` line: the fix holds for every order. Now run the same loop over the faulty build's six orders:

```sh
for order in AABB ABAB ABBA BAAB BABA BBAA; do /tmp/ordered_race $order | tail -n 1; done
```

On our target, only `AABB` and `BBAA` (one thread finishes before the other starts) ended with balance 2; the
other four lost the update, and `ABAB` lost it in ten repeats out of ten. This is the idea behind systematic
concurrency testing: when there are few pause points, you can run every order instead of sampling.

When you're done, stop the target with `mkqnximage --stop`.

## What you built, and where to go next

- A coordinator that releases threads step by step using only `MsgSend`, `MsgReceive` and `MsgReply`.
- A race that reproduces on every run, and a fix checked against every order.

Real programs have many more pause points, separate processes and restarts. [Interleave](../README.md) applies the
same idea at that scale on QNX 8: it searches orders with a bounded number of forced switches, shortens a failing
order, replays it, and checks the repair against the whole bounded search. Its checkpoint is the same `MsgSend`
([`native/qnx/checkpoint.c`](../native/qnx/checkpoint.c)).
