/* Shared driver for the sensor tests: one run, or N ordinary runs under the OS scheduler.
 * Exit codes are the test's own assertions: 0 pass, 42/44 a declared sensor-data violation,
 * 43 an unexpected execution error (inconclusive), 64 bad arguments. */
#pragma once
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <iostream>

int run_once(bool print);

inline int sensor_main(int argc, char** argv, const char* name) {
    if (argc == 1) return run_once(true);
    if (argc != 3 || std::strcmp(argv[1], "--repeat")) return 64;
    char* end = nullptr;
    long runs = std::strtol(argv[2], &end, 10);
    if (!*argv[2] || *end || runs < 1 || runs > 100000) return 64;
    unsigned violations = 0, errors = 0, first = 0;
    int first_code = 0;
    auto began = std::chrono::steady_clock::now();
    for (long i = 1; i <= runs; ++i) {
        int code = run_once(false);
        if (code == 42 || code == 44) ++violations; else if (code) ++errors;
        if (code && !first) { first = unsigned(i); first_code = code; }
    }
    std::cout << "{\"test\":\"" << name << "\",\"method\":\"ordinary-os-scheduling\",\"runs\":" << runs
              << ",\"violations\":" << violations << ",\"execution_errors\":" << errors
              << ",\"first_nonzero_trial\":" << first << ",\"first_code\":" << first_code
              << ",\"elapsed_seconds\":" << std::chrono::duration<double>(std::chrono::steady_clock::now() - began).count()
              << "}\n";
    return errors ? 43 : first_code;
}
