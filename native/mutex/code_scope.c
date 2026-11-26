/* Build an immutable caller map before application workers start. Hook paths
 * never invoke the loader or allocate memory while holding a runtime lock. */
#ifndef __QNXNTO__
#define _GNU_SOURCE
#include <link.h>
#define INFO_CONST
#else
#include <sys/link.h>
#define INFO_CONST const
#endif
#include "code_scope.h"
#include <stddef.h>
#include <string.h>

typedef struct {
    uintptr_t low,high,base;
    int kind;
    unsigned flags;
    char name[80];
} segment;
static segment segments[256];
static unsigned count,application_segments;
static int failed;

static int runtime(const char* name) {
    static const char* names[]={
        "libc.so.6","libc++.so.2","libstdc++.so.6","libgcc_s.so.1",
#ifdef __QNXNTO__
        "libm.so.3","ldqnx-64.so.2",
#else
        "libm.so.6","ld-linux-x86-64.so.2","libpthread.so.0","libdl.so.2",
#endif
        NULL};
    for(unsigned i=0;names[i];++i)if(!strcmp(name,names[i]))return 1;
    return 0;
}

static int discover(INFO_CONST struct dl_phdr_info* info,size_t size,void* context) {
    (void)size;
    const char* executable=context;
    const char* name=info->dlpi_name?info->dlpi_name:"";
    int application=!*name || !strcmp(name,executable);
    const char* base=strrchr(name,'/');
    base=base?base+1:name;
    for(unsigned i=0;i<info->dlpi_phnum;++i) {
        const __typeof__(*info->dlpi_phdr)* header=&info->dlpi_phdr[i];
        if(header->p_type!=PT_LOAD || !header->p_memsz)continue;
        uintptr_t address=(uintptr_t)info->dlpi_addr,offset=(uintptr_t)header->p_vaddr;
        if(count==256 || offset>UINTPTR_MAX-address || header->p_memsz>UINTPTR_MAX-(address+offset)) {
            failed=1;return 1;
        }
        segment* entry=&segments[count++];
        entry->low=address+offset;entry->high=entry->low+(uintptr_t)header->p_memsz;entry->base=address;
        entry->flags=header->p_flags;
        entry->kind=application?IM_SCOPE_APPLICATION:runtime(base)?IM_SCOPE_RUNTIME:IM_SCOPE_UNKNOWN;
        const char* label=application?"<executable>":base;
        size_t length=strlen(label);if(length>=sizeof(entry->name))length=sizeof(entry->name)-1;
        memcpy(entry->name,label,length);entry->name[length]=0;
        if(application && (entry->flags&PF_X))++application_segments;
    }
    return 0;
}
int im_scope_initialize(const char* executable) {
    count=application_segments=0;failed=0;
    int result=dl_iterate_phdr(discover,(void*)executable);
    return result || failed || !application_segments?-1:0;
}
static const segment* find(const void* caller) {
    uintptr_t address=(uintptr_t)caller;
    for(unsigned i=0;i<count;++i)if((segments[i].flags&PF_X) && address>=segments[i].low && address<segments[i].high)return &segments[i];
    return NULL;
}
int im_scope_kind(const void* caller) {const segment* s=find(caller);return s?s->kind:IM_SCOPE_UNKNOWN;}
const char* im_scope_name(const void* caller) {const segment* s=find(caller);return s?s->name:"<unmapped>";}
uintptr_t im_scope_offset(const void* caller) {const segment* s=find(caller);return (uintptr_t)caller-(s?s->base:0);}
int im_scope_runtime_storage(const void* object,size_t size) {
    uintptr_t address=(uintptr_t)object;
    if(!size)return 0;
    for(unsigned i=0;i<count;++i) {
        const segment* s=&segments[i];
        if(s->kind==IM_SCOPE_RUNTIME && (s->flags&PF_W) && address>=s->low &&
           address<s->high && size<=s->high-address)return 1;
    }
    return 0;
}
