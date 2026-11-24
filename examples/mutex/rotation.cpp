#include <spdlog/sinks/daily_file_sink.h>
#include <spdlog/details/log_msg.h>
#include <pthread.h>
#include <chrono>
#include <cstdio>
#include <memory>
#include <string>

struct Arguments { std::string filename; int result = 0; };
static void* rotate(void* value) {
    auto& argument = *static_cast<Arguments*>(value);
    try {
        spdlog::sinks::daily_file_sink_mt sink(argument.filename, 0, 0, false, 1);
        spdlog::details::log_msg message(spdlog::log_clock::now() + std::chrono::hours(48),
            spdlog::source_loc{}, "rotation-check", spdlog::level::info, "one rotation");
        sink.log(message);
        sink.flush();
    } catch (const std::exception& error) {
        std::fprintf(stderr, "rotation-exception: %s\n", error.what());
        argument.result = 5;
    }
    return nullptr;
}
int main(int argc, char** argv) {
    if (argc != 3) return 2;
    Arguments argument{std::string(argv[2]) + "/rotation.log"};
    pthread_t worker;
    if (pthread_create(&worker, nullptr, rotate, &argument)) return 3;
    if (pthread_join(worker, nullptr)) return 4;
    return argument.result;
}
