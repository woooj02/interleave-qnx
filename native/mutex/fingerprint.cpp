#include "fingerprint.hpp"
#include "../process/digest.hpp"
namespace interleave::mutex_adapter {
std::string sha256_file(const std::string& path) {
    return interleave::process::sha256_file(path);
}
}
