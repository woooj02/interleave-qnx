/* Independent POSIX application: no Interleave include, library or build import. */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <string.h>
static pthread_mutex_t a=PTHREAD_MUTEX_INITIALIZER,b=PTHREAD_MUTEX_INITIALIZER,recursive;
static pthread_cond_t condition=PTHREAD_COND_INITIALIZER;
static const char* mode;
static void* worker(void* value) {
    int second=(intptr_t)value;
    if (!strcmp(mode,"zero")) return 0;
    if (!strcmp(mode,"exit")) pthread_exit(0);
    if (!strcmp(mode,"condition")) {
        pthread_mutex_lock(&a); pthread_cond_wait(&condition,&a); return (void*)1;
    }
    if (!strcmp(mode,"recursive")) {
        int result=pthread_mutex_lock(&recursive) || pthread_mutex_lock(&recursive) ||
                   pthread_mutex_unlock(&recursive) || pthread_mutex_unlock(&recursive);
        return (void*)(intptr_t)result;
    }
    if (!strcmp(mode,"try")) {
        if (pthread_mutex_lock(&a)) return (void*)1;
        int result=pthread_mutex_trylock(&a);
        return (void*)(intptr_t)(pthread_mutex_unlock(&a) || result!=EBUSY);
    }
    if (!strcmp(mode,"lifetime")) {
        pthread_mutex_t local;
        int result=pthread_mutex_init(&local,0) || pthread_mutex_lock(&local) ||
                   pthread_mutex_unlock(&local) || pthread_mutex_destroy(&local);
        return (void*)(intptr_t)result;
    }
    if (!second && (pthread_mutex_lock(&recursive) || pthread_mutex_lock(&recursive))) return (void*)1;
    pthread_mutex_t *first=second?&b:&a,*next=second?&a:&b;
#ifdef FIXED_ORDER
    first=&a; next=&b;
#endif
    if (pthread_mutex_lock(first) || pthread_mutex_lock(next) || pthread_mutex_unlock(next) || pthread_mutex_unlock(first)) return (void*)1;
    if (!second && (pthread_mutex_unlock(&recursive) || pthread_mutex_unlock(&recursive))) return (void*)1;
    return 0;
}
int main(int argc,char** argv) {
    if (argc!=2) return 2;
    mode=argv[1];
    pthread_mutexattr_t attr;
    if (pthread_mutexattr_init(&attr) || pthread_mutexattr_settype(&attr,PTHREAD_MUTEX_RECURSIVE) ||
        pthread_mutex_init(&recursive,&attr) || pthread_mutexattr_destroy(&attr)) return 3;
    unsigned count=!strcmp(mode,"race")?2:1;
    pthread_t threads[2]; void* result;
    for (unsigned i=0;i<count;++i) if (pthread_create(&threads[i],0,worker,(void*)(intptr_t)i)) return 4;
    for (unsigned i=0;i<count;++i) if (pthread_join(threads[i],&result) || result) return 5;
    return pthread_mutex_destroy(&recursive)?6:0;
}
