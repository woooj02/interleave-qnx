/* QNX 8 worker-thread mutex interception. The launcher sets this environment
 * only in its owned child; no system library or global preload is changed. */
#include "wire.h"
#include "code_scope.h"
#include <dlfcn.h>
#include <errno.h>
#include <inttypes.h>
#include <pthread.h>
#include <semaphore.h>
#include <spawn.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <time.h>
#include <unistd.h>

typedef int (*mutex_fn)(pthread_mutex_t*);
static mutex_fn real_lock, real_try, real_unlock, real_destroy;
static int (*real_init)(pthread_mutex_t*,const pthread_mutexattr_t*);
static int (*real_create)(pthread_t*,const pthread_attr_t*,void*(*)(void*),void*);
static int (*real_join)(pthread_t,void**);
/* Calling lazy compiler TLS allocation from a mutex hook can recursively enter
 * that hook. Fixed QNX TID slots avoid allocation and are process-local. */
typedef struct {
    unsigned inside, active, retired, actor, notices, cpp_origin;
    uintptr_t cpp_mutex;
    uint64_t sequence, occurrence, cpp_calls;
} slot;
static slot slots[4096];
static _Atomic unsigned created, joined;
static _Atomic unsigned search_active;
static unsigned main_ready_sent;
static _Atomic uintptr_t observed_mutexes[4096];
static pthread_t worker_tids[IM_WORKERS];
static unsigned worker_joined[IM_WORKERS];
static unsigned expected;
static uint64_t nonce;
static pid_t server;
static int channel=-1, connection=-1, configured;

static slot* current(void) {
    uint64_t tid=(uint64_t)pthread_self();
    if (!tid || tid>=4096) _exit(170);
    return &slots[tid];
}
static void resolve(void) {
    if (real_lock && real_try && real_unlock && real_destroy && real_init && real_create && real_join) return;
    real_lock=(mutex_fn)dlsym(RTLD_NEXT,"pthread_mutex_lock");
    real_try=(mutex_fn)dlsym(RTLD_NEXT,"pthread_mutex_trylock");
    real_unlock=(mutex_fn)dlsym(RTLD_NEXT,"pthread_mutex_unlock");
    real_destroy=(mutex_fn)dlsym(RTLD_NEXT,"pthread_mutex_destroy");
    real_init=dlsym(RTLD_NEXT,"pthread_mutex_init");
    real_create=dlsym(RTLD_NEXT,"pthread_create");
    real_join=dlsym(RTLD_NEXT,"pthread_join");
    if (!real_lock || !real_try || !real_unlock || !real_destroy || !real_init || !real_create || !real_join) _exit(171);
}
static void exchange(unsigned kind,unsigned operation,pthread_mutex_t* mutex,unsigned type,int result) {
    slot* s=current();
    im_frame frame={0};
    frame.version=IM_VERSION; frame.kind=kind;
    frame.actor=s->active?s->actor:IM_MAIN;
    frame.operation=operation; frame.nonce=nonce; frame.tid=(uint64_t)pthread_self();
    frame.sequence=s->sequence++; frame.occurrence=s->occurrence;
    frame.cpp_calls=s->cpp_calls;
    frame.origin=s->cpp_origin==IM_SCOPE_APPLICATION && mutex && s->cpp_mutex==(uintptr_t)mutex;
    frame.address=(uint64_t)(uintptr_t)mutex; frame.mutex_kind=type; frame.result=result;
    if (kind==IM_REQUEST && (operation<=IM_UNLOCK || operation==IM_DESTROY)) {
        unsigned flags=mutex->__u.__count;
        if (flags&(_NTO_SYNC_SHARED|_NTO_SYNC_ROBUST|_NTO_SYNC_WAKEUP)) frame.kind=IM_UNSUPPORTED;
        frame.mutex_kind=!(flags&_NTO_SYNC_NONRECURSIVE)?0:(flags&_NTO_SYNC_NOERRORCHECK)?2:1;
        frame.initial_owner=mutex->__owner;
    }
    im_reply reply={0};
    uint64_t timeout=90000000000ULL; /* Above the maximum 60-second trial budget. */
    if (connection<0 || TimerTimeout(CLOCK_MONOTONIC,_NTO_TIMEOUT_SEND|_NTO_TIMEOUT_REPLY,NULL,&timeout,NULL)==-1 ||
        MsgSend(connection,&frame,sizeof(frame),&reply,sizeof(reply))!=0 || !reply.allowed ||
        memcmp(&reply.identity,&frame,sizeof(frame))) _exit(172);
}
static void unsupported(unsigned reason) {
    slot* s=current(); unsigned old=s->inside; s->inside=1;
    exchange(IM_UNSUPPORTED,reason,NULL,0,0); s->inside=old;
    _exit(173); /* A controller must never grant an unsupported operation. */
}
static int observed(pthread_mutex_t* mutex,int add) {
    uintptr_t address=(uintptr_t)mutex;
    if(!address)return 0;
    unsigned start=(unsigned)((address>>3)%4096);
    for(unsigned n=0;n<4096;++n) {
        _Atomic uintptr_t* item=&observed_mutexes[(start+n)%4096];
        uintptr_t value=atomic_load(item);
        if(value==address)return 1;
        if(!value) {
            if(!add)return 0;
            if(atomic_compare_exchange_strong(item,&value,address))return 1;
            if(value==address)return 1;
        }
    }
    if(add)unsupported(131);
    return 0;
}
static void notice(const char* api,const void* caller,unsigned bit) {
    slot* s=current();
    if(s->inside || !s->active || (s->notices&bit))return;
    s->notices|=bit;s->inside=1;
    char text[256];
    int count=snprintf(text,sizeof(text),"Interleave caller scope: %s from %s+0x%" PRIxPTR "\n",
                       api,im_scope_name(caller),im_scope_offset(caller));
    if(count>0)write(STDERR_FILENO,text,(size_t)count<sizeof(text)?(size_t)count:sizeof(text)-1);
    s->inside=0;
}
static int monitored(const void* caller,pthread_mutex_t* mutex) {
    slot* s=current();
    if (!configured || s->inside || s->retired) return 0;
    int kind=im_scope_kind(caller),known=observed(mutex,0);
    if (s->active) {
        if(kind==IM_SCOPE_APPLICATION || known ||
           (s->cpp_origin==IM_SCOPE_APPLICATION && s->cpp_mutex==(uintptr_t)mutex))return 1;
        if(kind!=IM_SCOPE_RUNTIME) {notice("unsupported caller",caller,1u<<31);unsupported(133);}
        return 0;
    }
    /* libc starts a new thread before our bridge can mark it as an actor. */
    if ((uint64_t)pthread_self()==1 && atomic_load(&search_active) && (kind==IM_SCOPE_APPLICATION || known)) unsupported(100);
    return 0;
}
im_cpp_token im_cpp_enter(const void* caller,void* mutex) {
    slot* s=current();im_cpp_token previous={s->cpp_origin,s->cpp_mutex};
    if(!configured || s->inside || !s->active)return previous;
    unsigned kind=im_scope_kind(caller);
    if(kind==IM_SCOPE_UNKNOWN) {notice("unsupported C++ caller",caller,1u<<31);unsupported(133);}
    s->cpp_origin=kind;s->cpp_mutex=(uintptr_t)mutex;
    if(kind==IM_SCOPE_APPLICATION) {observed(mutex,1);++s->cpp_calls;}
    return previous;
}
void im_cpp_leave(im_cpp_token previous) {
    slot* s=current();s->cpp_origin=previous.origin;s->cpp_mutex=previous.mutex;
}
void* im_cpp_lookup(const char* symbol) {
    slot* s=current();unsigned old=s->inside;s->inside=1;
    void* result=dlsym(RTLD_NEXT,symbol);s->inside=old;
    if(!result)_exit(171);
    return result;
}
static void* parent_watch(void* ignored) {
    (void)ignored; current()->inside=1; current()->retired=1;
    for (;;) {
        if (getppid()!=server) _exit(174);
        struct timespec delay={0,100000000}; nanosleep(&delay,NULL);
    }
    return NULL;
}
__attribute__((constructor)) static void initialize(void) {
    slot* s=current(); s->inside=1; resolve();
    const char *a=getenv("INTERLEAVE_MUTEX_SERVER"),*b=getenv("INTERLEAVE_MUTEX_CHANNEL"),
               *c=getenv("INTERLEAVE_MUTEX_NONCE"),*d=getenv("INTERLEAVE_MUTEX_WORKERS"),
               *e=getenv("INTERLEAVE_MUTEX_APPLICATION");
    if (!a || !b || !c || !d || !e || im_scope_initialize(e)) {
        const char message[]="Interleave initialization: executable caller map unavailable\n";
        write(STDERR_FILENO,message,sizeof(message)-1);_exit(175);
    }
    if (im_scope_kind((const void*)real_lock)!=IM_SCOPE_RUNTIME ||
        im_scope_kind((const void*)im_scope_initialize)!=IM_SCOPE_UNKNOWN) {
        const char message[]="Interleave initialization: runtime caller map is inconsistent\n";
        write(STDERR_FILENO,message,sizeof(message)-1);_exit(175);
    }
    server=(pid_t)strtol(a,NULL,10); channel=(int)strtol(b,NULL,10);
    nonce=strtoull(c,NULL,10); expected=(unsigned)strtoul(d,NULL,10);
    if (server!=getppid() || channel<0 || !nonce || !expected || expected>IM_WORKERS) _exit(175);
    connection=ConnectAttach(0,server,channel,_NTO_SIDE_CHANNEL,0);
    if (connection<0) _exit(175);
    configured=1; exchange(IM_HELLO,0,NULL,0,0);
    pthread_t watchdog;
    if (real_create(&watchdog,NULL,parent_watch,NULL)) _exit(175);
    s->inside=0;
}
typedef struct { void*(*function)(void*); void* argument; unsigned actor; } start_data;
static void* start_actor(void* value) {
    slot* s=current(); s->inside=1;
    start_data data=*(start_data*)value; free(value);
    s->actor=data.actor; s->active=1; s->sequence=0; s->occurrence=0;
    exchange(IM_START,0,NULL,0,0); atomic_store(&search_active,1); s->inside=0;
    void* result=data.function(data.argument);
    s->inside=1; exchange(IM_DONE,0,NULL,0,0);
    s->active=0; s->retired=1; s->inside=0;
    return result;
}
int pthread_create(pthread_t* thread,const pthread_attr_t* attr,void*(*function)(void*),void* argument) {
    resolve(); slot* s=current();
    if (s->inside || !configured) return real_create(thread,attr,function,argument);
    if (s->active || s->retired) unsupported(101);
    s->inside=1;
    unsigned actor=atomic_fetch_add(&created,1);
    if (actor>=expected) unsupported(102);
    start_data* data=malloc(sizeof(*data));
    if (!data) _exit(176);
    *data=(start_data){function,argument,actor};
    int result=real_create(thread,attr,start_actor,data); s->inside=0;
    if (result) { free(data); unsupported(103); }
    worker_tids[actor]=*thread;
    return result;
}
int pthread_join(pthread_t thread,void** result) {
    resolve(); slot* s=current();
    if (!configured || s->inside) return real_join(thread,result);
    if (s->active || s->retired) unsupported(104);
    unsigned index=0;
    while (index<atomic_load(&created) && worker_tids[index]!=thread) ++index;
    if (index>=atomic_load(&created) || worker_joined[index]) unsupported(104);
    unsigned old=s->inside; s->inside=1;
    if (!main_ready_sent) {
        if (atomic_load(&created)!=expected) unsupported(107);
        main_ready_sent=1;
        exchange(IM_MAIN_READY,0,NULL,0,0);
        atomic_store(&search_active,0);
    }
    int code=real_join(thread,result); s->inside=old;
    if (!code) {worker_joined[index]=1;atomic_fetch_add(&joined,1);}
    return code;
}
static int operation(pthread_mutex_t* mutex,unsigned op,mutex_fn function,const void* caller) {
    resolve(); if (!monitored(caller,mutex)) {
        slot* s=current();unsigned old=s->inside;s->inside=1;
        int result=function(mutex);s->inside=old;return result;
    }
    observed(mutex,1);
    slot* s=current(); s->inside=1; ++s->occurrence;
    exchange(IM_REQUEST,op,mutex,0,0);
    int result=function(mutex);
    exchange(IM_ACK,op,mutex,0,result); s->inside=0;
    return result;
}
int pthread_mutex_lock(pthread_mutex_t* m) { resolve(); return operation(m,IM_LOCK,real_lock,__builtin_return_address(0)); }
int pthread_mutex_trylock(pthread_mutex_t* m) { resolve(); return operation(m,IM_TRY,real_try,__builtin_return_address(0)); }
int pthread_mutex_unlock(pthread_mutex_t* m) { resolve(); return operation(m,IM_UNLOCK,real_unlock,__builtin_return_address(0)); }
int pthread_mutex_init(pthread_mutex_t* m,const pthread_mutexattr_t* attr) {
    resolve(); if (!monitored(__builtin_return_address(0),m)) return real_init(m,attr);
    observed(m,1);
    slot* s=current(); s->inside=1;
    int type=PTHREAD_MUTEX_DEFAULT,shared=PTHREAD_PROCESS_PRIVATE,robust=PTHREAD_MUTEX_STALLED;
    if (attr && (pthread_mutexattr_gettype(attr,&type) || pthread_mutexattr_getpshared(attr,&shared) ||
                 pthread_mutexattr_getrobust(attr,&robust))) unsupported(105);
    if (shared!=PTHREAD_PROCESS_PRIVATE || robust!=PTHREAD_MUTEX_STALLED) unsupported(106);
    unsigned kind=type==PTHREAD_MUTEX_RECURSIVE?0:type==PTHREAD_MUTEX_NORMAL?2:1;
    ++s->occurrence;
    exchange(IM_REQUEST,IM_INIT,m,kind,0);
    int result=real_init(m,attr); exchange(IM_ACK,IM_INIT,m,kind,result); s->inside=0; return result;
}
int pthread_mutex_destroy(pthread_mutex_t* m) { resolve(); return operation(m,IM_DESTROY,real_destroy,__builtin_return_address(0)); }

/* These primitives change the enabled set in ways the mutex model cannot
 * justify. An intercepted call from a registered worker invalidates a trial. */
#define UNSUPPORTED(name,prototype,arguments,reason,mutex) \
int name prototype { \
    const void* caller=__builtin_return_address(0); \
    if (monitored(caller,mutex)) {notice(#name,caller,1u<<(reason-110));unsupported(reason);} \
    if (configured) notice(#name,caller,1u<<(reason-110)); \
    slot* control_slot=current(); unsigned old=control_slot->inside; control_slot->inside=1; \
    int (*function) prototype=dlsym(RTLD_NEXT,#name); \
    if (!function) _exit(171); \
    int result=function arguments; control_slot->inside=old; return result; \
}
UNSUPPORTED(pthread_cond_wait,(pthread_cond_t* c,pthread_mutex_t* m),(c,m),110,m)
UNSUPPORTED(pthread_cond_timedwait,(pthread_cond_t* c,pthread_mutex_t* m,const struct timespec* t),(c,m,t),111,m)
UNSUPPORTED(pthread_mutex_timedlock,(pthread_mutex_t* m,const struct timespec* t),(m,t),112,m)
UNSUPPORTED(pthread_barrier_wait,(pthread_barrier_t* b),(b),113,(pthread_mutex_t*)b)
UNSUPPORTED(pthread_rwlock_rdlock,(pthread_rwlock_t* r),(r),114,(pthread_mutex_t*)r)
UNSUPPORTED(pthread_rwlock_wrlock,(pthread_rwlock_t* r),(r),115,(pthread_mutex_t*)r)
UNSUPPORTED(sem_wait,(sem_t* s),(s),116,(pthread_mutex_t*)s)
UNSUPPORTED(sem_timedwait,(sem_t* s,const struct timespec* t),(s,t),117,(pthread_mutex_t*)s)

pid_t fork(void) {
    if (configured && !current()->inside) unsupported(120);
    pid_t (*function)(void)=dlsym(RTLD_NEXT,"fork");
    if (!function) _exit(171);
    return function();
}
int posix_spawn(pid_t* pid,const char* file,const posix_spawn_file_actions_t* actions,
                const posix_spawnattr_t* attr,char* const argv[],char* const env[]) {
    if (configured && !current()->inside) unsupported(121);
    int (*function)(pid_t*,const char*,const posix_spawn_file_actions_t*,const posix_spawnattr_t*,char* const[],char* const[])=dlsym(RTLD_NEXT,"posix_spawn");
    if (!function) _exit(171);
    return function(pid,file,actions,attr,argv,env);
}
void pthread_exit(void* result) {
    if (configured && current()->active && !current()->inside) unsupported(122);
    void (*function)(void*)=dlsym(RTLD_NEXT,"pthread_exit");
    if (!function) _exit(171);
    current()->inside=1; function(result); _exit(177);
}
