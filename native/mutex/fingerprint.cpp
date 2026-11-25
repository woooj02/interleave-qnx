#include "fingerprint.hpp"
#include <algorithm>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <fcntl.h>
#include <stdexcept>
#include <unistd.h>
namespace interleave::mutex_adapter {
namespace {
uint32_t rotate(uint32_t n,unsigned bits) { return (n>>bits)|(n<<(32-bits)); }
constexpr uint32_t k[64]={
    0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
    0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
    0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
    0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
    0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
    0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
    0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
    0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2};
void compress(uint32_t h[8],const unsigned char* data) {
    uint32_t w[64];
    for(unsigned i=0;i<16;++i) w[i]=(uint32_t(data[4*i])<<24)|(uint32_t(data[4*i+1])<<16)|(uint32_t(data[4*i+2])<<8)|data[4*i+3];
    for(unsigned i=16;i<64;++i) {auto a=w[i-15],b=w[i-2];w[i]=w[i-16]+(rotate(a,7)^rotate(a,18)^(a>>3))+w[i-7]+(rotate(b,17)^rotate(b,19)^(b>>10));}
    auto a=h[0],b=h[1],c=h[2],d=h[3],e=h[4],f=h[5],g=h[6],v=h[7];
    for(unsigned i=0;i<64;++i) {auto x=v+(rotate(e,6)^rotate(e,11)^rotate(e,25))+((e&f)^(~e&g))+k[i]+w[i];
        auto y=(rotate(a,2)^rotate(a,13)^rotate(a,22))+((a&b)^(a&c)^(b&c));v=g;g=f;f=e;e=d+x;d=c;c=b;b=a;a=x+y;}
    h[0]+=a;h[1]+=b;h[2]+=c;h[3]+=d;h[4]+=e;h[5]+=f;h[6]+=g;h[7]+=v;
}
}
std::string sha256_file(const std::string& path) {
    /* Bulk POSIX reads avoid one C++ stream operation per 64-byte block on
     * the target. The full file is still checked before and after every trial. */
    int fd=open(path.c_str(),O_RDONLY);
    if(fd<0) throw std::runtime_error("fingerprint_open_failed");
    uint32_t h[8]={0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19};
    unsigned char buffer[65536],tail[128]{};size_t retained=0;uint64_t length=0;
    for(;;) {
        ssize_t count=read(fd,buffer,sizeof(buffer));
        if(count<0 && errno==EINTR) continue;
        if(count<0) {close(fd);throw std::runtime_error("fingerprint_read_failed");}
        if(!count) break;
        size_t n=size_t(count),offset=0;length+=n;
        if(retained) {size_t take=std::min(n,64-retained);memcpy(tail+retained,buffer,take);retained+=take;offset+=take;
            if(retained==64) {compress(h,tail);retained=0;}}
        for(;offset+64<=n;offset+=64) compress(h,buffer+offset);
        if(offset<n) {retained=n-offset;memcpy(tail,buffer+offset,retained);}
    }
    close(fd);tail[retained++]=0x80;
    size_t total=retained>56?128:64;memset(tail+retained,0,total-retained);
    uint64_t bits=length*8;for(unsigned i=0;i<8;++i) tail[total-1-i]=static_cast<unsigned char>(bits>>(8*i));
    compress(h,tail);if(total==128) compress(h,tail+64);
    constexpr char hex[]="0123456789abcdef";std::string result(64,'0');
    for(unsigned i=0;i<32;++i) {unsigned byte=(h[i/4]>>(24-8*(i%4)))&255;result[2*i]=hex[byte>>4];result[2*i+1]=hex[byte&15];}
    return result;
}
}
