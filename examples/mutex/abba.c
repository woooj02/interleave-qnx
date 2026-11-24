/* A client of pthreads only. It does not link or include Interleave. */
#include <pthread.h>
#include <stdint.h>
static pthread_mutex_t first=PTHREAD_MUTEX_INITIALIZER, second=PTHREAD_MUTEX_INITIALIZER;
static void* work(void* value) {
    int reverse=(intptr_t)value;
#ifdef FIXED_ORDER
    reverse=0;
#endif
    pthread_mutex_t *a=reverse?&second:&first,*b=reverse?&first:&second;
    if (pthread_mutex_lock(a) || pthread_mutex_lock(b)) return (void*)1;
    if (pthread_mutex_unlock(b) || pthread_mutex_unlock(a)) return (void*)1;
    return 0;
}
int main(void) {
    pthread_t a,b; void *x,*y;
    if (pthread_create(&a,0,work,0) || pthread_create(&b,0,work,(void*)1)) return 2;
    if (pthread_join(a,&x) || pthread_join(b,&y)) return 3;
    return x || y;
}
