#include "checkpoints.hpp"
#include "score/mw/com/impl/bindings/lola/rollback_synchronization.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <sstream>

using interleave::Checkpoints;

namespace {
struct Sample { std::uint64_t source; std::uint64_t sequence; int value; };
struct GatewayResult {
    Sample boundary{7, 10, 0};
    std::vector<Sample> publications{{7, 10, 20}};
    std::vector<Sample> received;
};

std::string quote(const std::string& value) {
    std::string result = "\"";
    for (char ch : value) {
        if (ch == '"' || ch == '\\') result += '\\';
        if (ch == '\n') result += "\\n";
        else result += ch;
    }
    return result + "\"";
}

void sample_json(const Sample& sample) {
    std::cout << "{\"source_instance\":" << sample.source
              << ",\"sequence\":" << sample.sequence << ",\"value\":" << sample.value << "}";
}

void sample_list(const std::vector<Sample>& samples) {
    std::cout << '[';
    bool first = true;
    for (const auto& sample : samples) {
        if (!first) std::cout << ',';
        sample_json(sample);
        first = false;
    }
    std::cout << ']';
}

GatewayResult gateway_case(Checkpoints& scheduler, bool fixed,
                           const std::map<int, int>& constraints, int bound, int depth) {
    GatewayResult result;
    std::mutex state_mutex;
    Sample slot = result.publications.front();
    bool ready = false;
    std::uint64_t cursor = 0;
    bool received_fresh = false;
    // Session warm-up: the publisher captures its committed sequence and reports
    // that exact boundary directly. Neither gateway variant supplies this oracle.
    result.boundary = {slot.source, slot.sequence, 0};

    auto activation = scheduler.actor(0, [&] {
        scheduler.arrive(0, "activation.begin");
        {
            std::lock_guard<std::mutex> lock(state_mutex);
            if (fixed) cursor = result.boundary.sequence;
            ready = true;
        }
        scheduler.arrive(0, "activation.ready");
        if (!fixed) {
            std::lock_guard<std::mutex> lock(state_mutex);
            cursor = result.boundary.sequence;
        }
        scheduler.arrive(0, "activation.complete");
    });
    auto forwarder = scheduler.actor(1, [&] {
        bool first_read = true;
        while (!received_fresh) {
            scheduler.arrive(1, "forwarder.before_read", [&] {
                std::lock_guard<std::mutex> lock(state_mutex);
                return ready && (first_read || slot.sequence > cursor);
            });
            {
                std::lock_guard<std::mutex> lock(state_mutex);
                if (slot.sequence > cursor) {
                    result.received.push_back(slot);
                    cursor = slot.sequence;
                    received_fresh = slot.source == result.boundary.source &&
                                     slot.sequence > result.boundary.sequence;
                }
            }
            first_read = false;
            scheduler.arrive(1, "forwarder.after_read");
        }
    });
    auto publisher = scheduler.actor(2, [&] {
        scheduler.arrive(2, "publisher.before_commit");
        {
            std::lock_guard<std::mutex> lock(state_mutex);
            slot = {7, 11, 80};
            result.publications.push_back(slot);
        }
        scheduler.arrive(2, "publisher.committed");
    });
    scheduler.run(constraints, bound, depth);
    activation.join();
    forwarder.join();
    publisher.join();
    scheduler.rethrow_error();
    return result;
}

struct Logs {
    std::array<bool, 2> active{true, true};
    std::array<bool, 2> marked{false, false};
    int preparations = 0;
    void prepare() { ++preparations; marked = active; }
    void rollback_one() {
        for (std::size_t i = 0; i < active.size(); ++i) {
            if (active[i] && marked[i]) { active[i] = false; marked[i] = false; return; }
        }
    }
};

Logs registry_case(Checkpoints& scheduler, const std::map<int, int>& constraints,
                   int bound, int depth) {
    using namespace score::mw::com::impl::lola;
    RollbackSynchronization registry;
    const SkeletonInstanceIdentifier instance{1, 1};
    Logs logs;
    auto caller = [&](int actor) {
        scheduler.arrive(actor, "proxy.before_entry");
#ifdef FIXED_REVISION
        auto& entry = registry.GetEntry(instance);
#else
        auto [mutex, existed] = registry.GetMutex(instance);
#endif
        scheduler.arrive(actor, "proxy.entry_obtained");
        {
#ifdef FIXED_REVISION
            std::lock_guard<std::mutex> guard(entry.mutex);
            if (!entry.rollback_prepared) { logs.prepare(); entry.rollback_prepared = true; }
#else
            std::lock_guard<std::mutex> guard(mutex);
            if (!existed) logs.prepare();
#endif
            logs.rollback_one();
        }
        scheduler.arrive(actor, "proxy.rollback_complete");
    };
    auto a = scheduler.actor(0, [&] { caller(0); });
    auto b = scheduler.actor(1, [&] { caller(1); });
    scheduler.run(constraints, bound, depth);
    a.join(); b.join(); scheduler.rethrow_error();
    return logs;
}

std::map<int, int> parse_constraints(const std::string& text) {
    std::map<int, int> result;
    std::stringstream stream(text);
    std::string token;
    while (std::getline(stream, token, ',')) {
        const auto colon = token.find(':');
        if (colon == std::string::npos) throw std::invalid_argument("invalid constraint");
        const int index = std::stoi(token.substr(0, colon));
        const int actor = std::stoi(token.substr(colon + 1));
        if (index < 0 || actor < 0 || !result.emplace(index, actor).second)
            throw std::invalid_argument("invalid or duplicate constraint");
    }
    return result;
}

void ids_json(const std::vector<int>& ids) {
    std::cout << '[';
    for (std::size_t i = 0; i < ids.size(); ++i) {
        if (i) std::cout << ',';
        std::cout << ids[i];
    }
    std::cout << ']';
}
}  // namespace

int main(int argc, char** argv) {
    try {
        std::map<std::string, std::string> args;
        for (int i = 1; i < argc; i += 2) {
            if (i + 1 == argc || !args.emplace(argv[i], argv[i + 1]).second)
                throw std::invalid_argument("arguments must be unique key/value pairs");
        }
        for (const auto& item : args)
            if (item.first != "--scenario" && item.first != "--constraints" &&
                item.first != "--bound" && item.first != "--max-grants")
                throw std::invalid_argument("unknown argument");
        const auto scenario = args.at("--scenario");
        const int bound = std::stoi(args.at("--bound"));
        const int depth = std::stoi(args.at("--max-grants"));
        if (bound < 0 || bound > 8 || depth < 1 || depth > 1000)
            throw std::invalid_argument("invalid search limits");
        const auto constraints = parse_constraints(args.count("--constraints") ? args.at("--constraints") : "");
        Checkpoints scheduler(scenario == "gateway" ? 3 : 2);
        GatewayResult gateway;
        Logs logs;
#ifdef FIXED_REVISION
        constexpr bool fixed = true;
#else
        constexpr bool fixed = false;
#endif
        if (scenario == "gateway") gateway = gateway_case(scheduler, fixed, constraints, bound, depth);
        else if (scenario == "registry") logs = registry_case(scheduler, constraints, bound, depth);
        else throw std::invalid_argument("unknown scenario");
        std::cout << "{\"schema_version\":1,\"platform\":\"host-threaded\",\"scenario\":"
                  << quote(scenario) << ",\"variant\":" << quote(fixed ? "fixed" : "faulty")
                  << ",\"status\":" << quote(scheduler.status)
                  << ",\"completion_policy\":\"continue_enabled_else_lowest_v1\""
                  << ",\"restart_kind\":\"modeled_fixture\",\"restarts\":"
                  << (scenario == "gateway" ? 1 : 0) << ",\"decisions\":[";
        for (std::size_t i = 0; i < scheduler.decisions.size(); ++i) {
            if (i) std::cout << ',';
            const auto& d = scheduler.decisions[i];
            std::cout << "{\"actor\":" << d.actor << ",\"checkpoint\":" << quote(d.checkpoint)
                      << ",\"enabled\":";
            ids_json(d.enabled);
            std::cout << ",\"choices\":"; ids_json(d.choices);
            std::cout << ",\"preemptions\":" << d.preemptions
                      << ",\"selection\":"
                      << quote(constraints.count(static_cast<int>(i)) ? "constraint" : "completion_policy")
                      << '}';
        }
        std::cout << "],\"observations\":{";
        if (scenario == "gateway") {
            std::cout << "\"publisher_boundary\":"; sample_json(gateway.boundary);
            std::cout << ",\"publications\":"; sample_list(gateway.publications);
            std::cout << ",\"consumer_samples\":"; sample_list(gateway.received);
        } else {
            std::cout << "\"preparations\":" << logs.preparations
                      << ",\"remaining_active_logs\":"
                      << (static_cast<int>(logs.active[0]) + static_cast<int>(logs.active[1]));
        }
        std::cout << "}}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 2;
    }
}

