#include "protocol.hpp"
#include "state.hpp"
#include "digest.hpp"
#include "build_metadata.hpp"
#include "score/mw/com/impl/bindings/lola/rollback_synchronization.h"
#include <nlohmann/json.hpp>

#include <algorithm>
#include <atomic>
#include <cstdlib>
#include <iostream>
#include <map>
#include <mutex>
#include <optional>
#include <set>
#include <signal.h>
#include <spawn.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <thread>

extern char** environ;
using namespace interleave::process;
using json = nlohmann::json;

namespace {
#ifdef FIXED_REVISION
constexpr bool Fixed = true;
#else
constexpr bool Fixed = false;
#endif
volatile sig_atomic_t Interrupted = 0;
void interrupted(int) { Interrupted = 1; }

json sample_json(const Frame& frame) {
    return {{"source_instance", frame.source}, {"sequence", frame.sequence},
            {"value", frame.value}, {"gateway_session", frame.session}};
}

Frame sample_frame(Event event, Sample sample) {
    Frame frame;
    frame.event = event; frame.source = sample.source; frame.sequence = sample.sequence;
    frame.value = sample.value; frame.session = sample.session;
    return frame;
}

struct WorkerConfig {
    std::string role, memory;
    std::uint64_t trial = 0, incarnation = 1;
    pid_t server = 0;
    int channel = -1;
    unsigned max_restarts = 1;
    std::array<int, 4> descriptors{{-1, -1, -1, -1}};
    Client client(unsigned actor) const {
        return Client(actor, trial, incarnation, descriptors.at(actor), server, channel);
    }
};

void park(SharedState& state) {
    Lock lock(state);
    while (!state.worker_release) lock.wait();
}

void publisher(const WorkerConfig& config, SharedState& state) {
    auto client = config.client(2);
    {
        Lock lock(state);
        state.publisher_pid = getpid();
        state.ring[state.ring_count++] = {7, 9, 0, 10};
        state.boundary = 9; state.boundary_source = 7; state.boundary_session = 1;
    }
    client.observe(sample_frame(Event::Published, {7, 9, 0, 10}));
    client.observe(sample_frame(Event::Boundary, {7, 9, 1, 0}));
    {
        Lock lock(state);
        state.ring[state.ring_count++] = {7, 10, 0, 20};
    }
    client.arrive(Point::FirstCommit, sample_frame(Event::Published, {7, 10, 0, 20}));
    {
        Lock lock(state);
        state.ring[state.ring_count++] = {7, 11, 0, 40};
    }
    client.arrive(Point::Capture, sample_frame(Event::Published, {7, 11, 0, 40}));
    Frame boundary;
    {
        Lock lock(state);
        if (state.requested_session) {
            state.boundary = state.ring[state.ring_count - 1].sequence;
            state.boundary_source = 7;
            state.boundary_session = state.requested_session;
        }
        boundary = sample_frame(Event::Boundary, {7, state.boundary, state.boundary_session, 0});
    }
    client.arrive(Point::Captured, boundary);
    {
        Lock lock(state);
        state.ring[state.ring_count++] = {7, 12, 0, 80};
    }
    client.arrive(Point::DuringHandshake, sample_frame(Event::Published, {7, 12, 0, 80}));
    {
        Lock lock(state);
        state.replied_session = state.boundary_session;
        state.publisher_done = 1;
    }
    client.done();
}

void gateway(const WorkerConfig& config, SharedState& state) {
    {
        Lock lock(state);
        state.gateway_pid = getpid(); state.gateway_session = config.incarnation;
        state.gateway_source = config.incarnation == 1 ? 7 : 0;
        state.cursor = config.incarnation == 1 ? 10 : 0;
        state.ready = config.incarnation == 1;
    }
    std::exception_ptr failure;
    std::mutex error_mutex;
    auto guarded = [&](auto function) {
        return std::thread([&, function] {
            try { function(); }
            catch (...) { std::lock_guard<std::mutex> lock(error_mutex); failure = std::current_exception(); }
        });
    };
    auto activation = guarded([&] {
        auto client = config.client(0);
        if (config.incarnation == 1) {
            client.arrive(Point::OldActive);
        } else {
            client.arrive(Point::RequestBoundary);
            { Lock lock(state); state.requested_session = config.incarnation; }
            client.arrive(Point::InstallSession);
            {
                Lock lock(state);
                state.gateway_source = state.boundary_source;
                if (Fixed) state.cursor = state.boundary;
                state.ready = 1;
            }
            client.arrive(Point::Ready);
            if (!Fixed) { Lock lock(state); state.cursor = state.boundary; }
            client.arrive(Point::ActivationComplete);
        }
        client.done();
    });
    auto forwarder = guarded([&] {
        auto client = config.client(1);
        while (true) {
            client.arrive(Point::ForwardRead);
            Lock lock(state);
            Sample sample{};
            if (!next_sample(state, sample)) {
                require(state.publisher_done, "forwarder_granted_without_data");
                break;
            }
            state.packet = sample; state.packet_pending = 1; state.packet_acknowledged = 0;
            pthread_cond_broadcast(&state.changed);
            while (!state.packet_acknowledged) lock.wait();
            state.cursor = sample.sequence;
        }
        client.done();
    });
    activation.join(); forwarder.join();
    if (failure) std::rethrow_exception(failure);
}

void consumer(const WorkerConfig& config, SharedState& state) {
    auto client = config.client(3);
    { Lock lock(state); state.consumer_pid = getpid(); state.consumer_ready = 1; }
    client.observe({});
    while (true) {
        Sample sample{};
        unsigned health = 0;
        {
            Lock lock(state);
            while (!state.packet_pending && !state.consumer_shutdown) lock.wait();
            if (!state.packet_pending) break;
            sample = state.packet;
            health = (state.publisher_pid > 0 && kill(state.publisher_pid, 0) == 0 ? 1u : 0u) |
                     (state.gateway_pid > 0 && kill(state.gateway_pid, 0) == 0 ? 2u : 0u) | 4u;
        }
        Frame event = sample_frame(Event::Consumed, sample);
        event.health = health;
        client.observe(event);
        {
            Lock lock(state);
            state.packet_pending = 0; state.packet_acknowledged = 1;
            pthread_cond_broadcast(&state.changed);
        }
    }
    client.done();
}

void registry(const WorkerConfig& config, SharedState& state) {
    using namespace score::mw::com::impl::lola;
    RollbackSynchronization synchronization;
    const SkeletonInstanceIdentifier instance{1, 1};
    std::array<bool, 2> active{{true, true}}, marked{{false, false}};
    unsigned preparations = 0;
    std::exception_ptr failure;
    std::mutex error_mutex;
    auto caller = [&](unsigned actor) {
        try {
            auto client = config.client(actor);
            client.arrive(Point::BeforeEntry);
#ifdef FIXED_REVISION
            auto& entry = synchronization.GetEntry(instance);
#else
            auto [mutex, existed] = synchronization.GetMutex(instance);
#endif
            client.arrive(Point::EntryObtained);
            {
#ifdef FIXED_REVISION
                std::lock_guard<std::mutex> lock(entry.mutex);
                bool prepare = !entry.rollback_prepared;
                entry.rollback_prepared = true;
#else
                std::lock_guard<std::mutex> lock(mutex);
                bool prepare = !existed;
#endif
                if (prepare) { ++preparations; marked = active; }
                for (unsigned i = 0; i < 2; ++i) {
                    if (active[i] && marked[i]) { active[i] = false; marked[i] = false; break; }
                }
            }
            client.arrive(Point::RollbackComplete);
            client.done();
        } catch (...) { std::lock_guard<std::mutex> lock(error_mutex); failure = std::current_exception(); }
    };
    std::thread first([&] { caller(0); }), second([&] { caller(1); });
    first.join(); second.join();
    if (failure) std::rethrow_exception(failure);
    Lock lock(state);
    state.preparations = preparations;
    state.remaining_logs = static_cast<unsigned>(active[0]) + static_cast<unsigned>(active[1]);
}

int worker(int argc, char** argv) {
    require(argc == 24, "invalid_worker_arguments");
    std::map<std::string, std::string> args;
    for (int i = 2; i < argc; i += 2) require(args.emplace(argv[i], argv[i+1]).second, "duplicate_worker_argument");
    WorkerConfig config;
    config.role = args.at("--role"); config.memory = args.at("--memory");
    config.trial = std::stoull(args.at("--trial")); config.incarnation = std::stoull(args.at("--incarnation"));
    config.server = static_cast<pid_t>(std::stol(args.at("--server")));
    config.channel = std::stoi(args.at("--channel"));
    config.max_restarts = static_cast<unsigned>(std::stoul(args.at("--restarts")));
    for (unsigned i = 0; i < 4; ++i) config.descriptors[i] = std::stoi(args.at("--fd" + std::to_string(i)));
    require(config.memory == "/interleave-" + std::to_string(config.server) + "-" + std::to_string(config.trial),
            "shared_memory_identity_mismatch");
    try {
        Memory memory(config.memory, false);
        if (config.role == "publisher") publisher(config, memory.state());
        else if (config.role == "gateway") gateway(config, memory.state());
        else if (config.role == "consumer") consumer(config, memory.state());
        else if (config.role == "registry") registry(config, memory.state());
        else throw std::runtime_error("unsupported_worker_role");
        park(memory.state());
    } catch (...) {
        // Every worker error invalidates the whole trial. Retire only this
        // validated trial name even if the dead coordinator has not been reaped.
        // Existing mappings remain valid until their processes are collected.
        shm_unlink(config.memory.c_str());
        throw;
    }
    return 0;
}

void exact_keys(const json& value, const std::set<std::string>& keys) {
    require(value.is_object(), "manifest_must_be_object");
    for (auto item = value.begin(); item != value.end(); ++item) require(keys.count(item.key()), "unknown_manifest_field");
}

int integer(const json& value, int low, int high) {
    require(value.is_number_integer(), "manifest_integer_required");
    auto number = value.get<std::int64_t>();
    require(number >= low && number <= high, "manifest_integer_out_of_bounds");
    return static_cast<int>(number);
}

struct Actor {
    std::optional<Received> pending;
    std::uint64_t incarnation = 1, occurrence = 0;
    pid_t pid = 0;
    bool done = false;
};
struct Child { pid_t pid; bool reaped = false; };

class Trial {
    std::string executable_;
    const json request_;
    unsigned count_;
    std::uint64_t trial_;
    unsigned restarts_, restart_at_, bound_, depth_;
    Clock::time_point deadline_;
    Memory memory_;
    Server server_;
    std::array<Actor, 4> actors_;
    std::vector<Child> children_;
    std::map<unsigned, unsigned> constraints_;
    int running_ = -1, previous_ = -1;
    unsigned preemptions_ = 0;
    bool restarted_ = false, observer_ready_ = false;
    json result_;

    pid_t spawn(const std::string& role, std::vector<unsigned> actors, unsigned incarnation) {
        for (unsigned actor : actors) server_.prepare(actor);
        posix_spawn_file_actions_t actions;
        require(posix_spawn_file_actions_init(&actions) == 0, "spawn_actions_failed");
        std::vector<std::string> args{executable_, "--worker", "--role", role,
            "--memory", memory_.name(), "--trial", std::to_string(trial_),
            "--incarnation", std::to_string(incarnation), "--server", std::to_string(getpid()),
            "--channel", std::to_string(server_.channel()), "--restarts", std::to_string(restarts_)};
        for (unsigned i = 0; i < 4; ++i) {
            int fd = -1;
#ifndef __QNXNTO__
            if (std::find(actors.begin(), actors.end(), i) != actors.end()) {
                fd = 200 + static_cast<int>(i);
                require(posix_spawn_file_actions_adddup2(&actions, server_.child_fd(i), fd) == 0, "spawn_descriptor_failed");
            }
#endif
            args.push_back("--fd" + std::to_string(i)); args.push_back(std::to_string(fd));
        }
        std::vector<char*> pointers;
        for (auto& arg : args) pointers.push_back(arg.data());
        pointers.push_back(nullptr);
        pid_t pid;
        int error = posix_spawn(&pid, executable_.c_str(), &actions, nullptr, pointers.data(), environ);
        posix_spawn_file_actions_destroy(&actions);
        require(error == 0, "worker_spawn_failed");
        children_.push_back({pid, false});
        for (unsigned actor : actors) {
            actors_[actor] = Actor{}; actors_[actor].incarnation = incarnation; actors_[actor].pid = pid;
            server_.spawned(actor);
        }
        return pid;
    }
    int reap(pid_t pid) {
        int status = 0;
        while (true) {
            pid_t got = waitpid(pid, &status, WNOHANG);
            if (got == pid) break;
            require(got == 0 && Clock::now() < deadline_, "worker_exit_timeout");
            timespec interval{0, 1000000}; nanosleep(&interval, nullptr);
        }
        for (auto& child : children_) if (child.pid == pid) child.reaped = true;
        return status;
    }
    void restart() {
        pid_t old = actors_[0].pid;
        require(kill(old, SIGKILL) == 0, "gateway_termination_failed");
        int status = reap(old);
        require(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL, "gateway_not_terminated_by_fault");
        json retired = json::array();
        for (unsigned actor : {0u, 1u}) {
            if (actors_[actor].pending)
                retired.push_back({{"actor", actor}, {"incarnation", actors_[actor].incarnation},
                                   {"occurrence", actors_[actor].pending->frame.occurrence},
                                   {"receive_handle", static_cast<std::uint64_t>(actors_[actor].pending->handle)}});
            actors_[actor].pending.reset(); server_.retire(actor);
        }
        if (previous_ == 0 || previous_ == 1) previous_ = -1;
        pid_t replacement = spawn("gateway", {0, 1}, 2);
        result_["fault_decisions"].push_back({{"action", "restart"}, {"placement_grant", restart_at_},
            {"preemption_cost", 0}, {"retired_incarnation", 1}, {"replacement_incarnation", 2},
            {"terminated_pid", old}, {"replacement_pid", replacement}, {"signal", SIGKILL},
            {"retired_requests", retired}});
        result_["restarts"] = 1;
        restarted_ = true;
    }
    void receive() {
        require(!Interrupted, "control_interrupted");
        Received received = server_.receive(deadline_);
        Frame frame = received.frame;
        require(frame.version == ProtocolVersion && frame.actor < (count_ == 3 ? 4u : 2u) &&
                received.endpoint == static_cast<int>(frame.actor) && frame.trial == trial_ &&
                frame.reserved == 0 && frame.padding == 0, "control_request_identity_mismatch");
        Actor& actor = actors_[frame.actor];
        require(frame.incarnation == actor.incarnation && frame.occurrence == actor.occurrence &&
                !actor.done && !actor.pending, "stale_actor_or_checkpoint");
#ifdef __QNXNTO__
        require(received.pid == actor.pid, "control_sender_identity_mismatch");
#endif
        ++actor.occurrence;
        auto& observations = result_["observations"];
        if (frame.event == Event::Published || frame.event == Event::Boundary) {
            require(frame.actor == 2, "publisher_oracle_identity_mismatch");
            if (frame.event == Event::Published) observations["publications"].push_back(sample_json(frame));
            else {
                json boundary{{"source_instance", frame.source}, {"sequence", frame.sequence},
                              {"gateway_session", frame.session}, {"publisher_occurrence", frame.occurrence}};
                observations["publisher_boundaries"].push_back(boundary);
                observations["publisher_boundary"] = boundary;
            }
        } else if (frame.event == Event::Consumed) {
            require(frame.actor == 3, "consumer_observer_identity_mismatch");
            json sample = sample_json(frame); sample["processes_alive"] = frame.health == 7;
            sample["coordinator_grant"] = result_["decisions"].empty() ? 0 : result_["decisions"].size() - 1;
            observations["consumer_samples"].push_back(sample);
        } else require(frame.event == Event::None, "unsupported_observation");
        if (frame.kind == Kind::Observation) {
            if (frame.actor == 3) observer_ready_ = true;
            server_.reply(received);
        } else if (frame.kind == Kind::Done) {
            server_.reply(received); actor.done = true; server_.retire(frame.actor);
            if (running_ == static_cast<int>(frame.actor)) running_ = -1;
        } else {
            require(frame.kind == Kind::Arrival && frame.actor < count_ && frame.point != Point::None &&
                    std::string(point_name(frame.point)) != "none", "unsupported_checkpoint_request");
            actor.pending = received;
            if (running_ == static_cast<int>(frame.actor)) running_ = -1;
        }
    }
    bool stable() const {
        if (running_ != -1 || (count_ == 3 && !observer_ready_)) return false;
        for (unsigned i = 0; i < count_; ++i) if (!actors_[i].done && !actors_[i].pending) return false;
        return true;
    }
    bool finished() const {
        for (unsigned i = 0; i < count_; ++i) if (!actors_[i].done) return false;
        return true;
    }
    bool enabled(unsigned actor) {
        if (!actors_[actor].pending) return false;
        Point point = actors_[actor].pending->frame.point;
        Lock lock(memory_.state());
        auto& state = memory_.state();
        if (point == Point::InstallSession) return state.replied_session == actors_[actor].incarnation;
        if (point == Point::Capture) return state.requested_session == 2 || restarts_ == 0;
        if (point == Point::ForwardRead) {
            Sample sample{};
            return state.ready && (next_sample(state, sample) || state.publisher_done);
        }
        return true;
    }
public:
    Trial(std::string executable, json request)
        : executable_(std::move(executable)), request_(std::move(request)),
          count_(request_.at("scenario") == "gateway" ? 3u : 2u), trial_(request_.at("trial_id").get<std::uint64_t>()),
          restarts_(integer(request_.at("max_restarts"), 0, 1)), restart_at_(integer(request_.at("restart_at"), 0, 2)),
          bound_(integer(request_.at("bound"), 0, 2)), depth_(integer(request_.at("max_grants"), 1, 1000)),
          deadline_(Clock::now() + std::chrono::milliseconds(integer(request_.at("timeout_ms"), 100, 86400000))),
          memory_("/interleave-" + std::to_string(getpid()) + "-" + std::to_string(trial_), true) {
        require(request_.at("scenario") == "gateway" || request_.at("scenario") == "registry", "unsupported_scenario");
        require(request_.at("contract") == (count_ == 3 ? "fresh-only" : "rollback-complete"), "unsupported_contract");
        require(trial_ > 0 && request_.at("trial_id").is_number_unsigned(), "invalid_trial_identity");
        require(request_.at("constraints").is_object(), "invalid_constraints");
        for (auto item = request_["constraints"].begin(); item != request_["constraints"].end(); ++item) {
            unsigned index = static_cast<unsigned>(std::stoul(item.key()));
            require(std::to_string(index) == item.key() && index < depth_, "invalid_constraint_index");
            constraints_.emplace(index, static_cast<unsigned>(integer(item.value(), 0, static_cast<int>(count_ - 1))));
        }
        result_ = {{"schema_version", 1}, {"platform", Platform}, {"control_transport", ControlTransport},
            {"scenario", request_["scenario"]}, {"variant", Fixed ? "fixed" : "faulty"}, {"status", "complete"},
            {"trial_id", trial_}, {"completion_policy", CompletionPolicy}, {"restart_kind", "process"},
            {"restarts", 0}, {"fault_decisions", json::array()}, {"decisions", json::array()},
            {"observations", {{"publications", json::array()}, {"publisher_boundaries", json::array()},
                               {"consumer_samples", json::array()}}},
            {"consumer_execution", "separate observer process; synchronous data acknowledgement within a forwarder grant"}};
    }
    ~Trial() {
        // No state lock on failure: a terminated actor might have owned it.
        for (auto& child : children_) if (!child.reaped) kill(child.pid, SIGKILL);
        for (auto& child : children_) if (!child.reaped) {
            int status; while (waitpid(child.pid, &status, 0) == -1 && errno == EINTR) {}
        }
    }
    json run() {
        auto started = Clock::now();
        try {
            if (count_ == 3) {
                result_["processes"]["consumer"] = spawn("consumer", {3}, 1);
                result_["processes"]["publisher"] = spawn("publisher", {2}, 1);
                result_["processes"]["initial_gateway"] = spawn("gateway", {0, 1}, 1);
            } else {
                restarts_ = 0;
                result_["processes"]["registry"] = spawn("registry", {0, 1}, 1);
            }
            while (true) {
                while (!stable()) receive();
                // No future reattachment after this point; mappings survive the
                // unlink and disappear even if the coordinator subsequently dies.
                if (count_ == 2 || restarts_ == 0 || restarted_) memory_.seal();
                if (finished()) break;
                if (result_["decisions"].size() >= depth_) { result_["status"] = "depth_exhausted"; break; }
                if (count_ == 3 && restarts_ && !restarted_ && result_["decisions"].size() == restart_at_) {
                    restart(); continue;
                }
                std::vector<unsigned> enabled_actors, choices;
                for (unsigned actor = 0; actor < count_; ++actor) if (enabled(actor)) enabled_actors.push_back(actor);
                if (enabled_actors.empty()) { result_["status"] = "unsupported_block"; break; }
                bool previous_enabled = previous_ >= 0 && std::find(enabled_actors.begin(), enabled_actors.end(),
                                                                 static_cast<unsigned>(previous_)) != enabled_actors.end();
                for (unsigned actor : enabled_actors) {
                    unsigned cost = previous_enabled && actor != static_cast<unsigned>(previous_) ? 1u : 0u;
                    if (preemptions_ + cost <= bound_) choices.push_back(actor);
                }
                unsigned chosen = previous_enabled ? static_cast<unsigned>(previous_) : choices.front();
                auto constraint = constraints_.find(static_cast<unsigned>(result_["decisions"].size()));
                if (constraint != constraints_.end()) {
                    chosen = constraint->second;
                    if (std::find(choices.begin(), choices.end(), chosen) == choices.end()) {
                        result_["status"] = "invalid_schedule"; break;
                    }
                }
                if (previous_enabled && chosen != static_cast<unsigned>(previous_)) ++preemptions_;
                Received received = *actors_[chosen].pending;
                server_.reply(received);
                result_["decisions"].push_back({{"actor", chosen}, {"checkpoint", point_name(received.frame.point)},
                    {"receive_handle", static_cast<std::uint64_t>(received.handle)},
                    {"incarnation", received.frame.incarnation}, {"occurrence", received.frame.occurrence},
                    {"enabled", enabled_actors}, {"choices", choices}, {"preemptions", preemptions_},
                    {"selection", constraint == constraints_.end() ? "completion_policy" : "constraint"}});
                actors_[chosen].pending.reset();
                running_ = previous_ = static_cast<int>(chosen);
            }
            if (result_["status"] == "complete") {
                require(!count_ || !restarts_ || restarted_, "required_restart_not_executed");
                if (!constraints_.empty() && constraints_.rbegin()->first >= result_["decisions"].size())
                    result_["status"] = "invalid_schedule";
            }
            if (result_["status"] == "complete") {
                if (count_ == 3) {
                    { Lock lock(memory_.state()); memory_.state().consumer_shutdown = 1; pthread_cond_broadcast(&memory_.state().changed); }
                    while (!actors_[3].done) receive();
                }
                { Lock lock(memory_.state()); memory_.state().worker_release = 1; pthread_cond_broadcast(&memory_.state().changed); }
                for (auto& child : children_) if (!child.reaped) {
                    int status = reap(child.pid);
                    require(WIFEXITED(status) && WEXITSTATUS(status) == 0, "worker_failed");
                }
                if (count_ == 2) {
                    Lock lock(memory_.state());
                    result_["observations"]["preparations"] = memory_.state().preparations;
                    result_["observations"]["remaining_active_logs"] = memory_.state().remaining_logs;
                }
                memory_.clean_exit();
            }
        } catch (const std::exception& error) {
            result_["status"] = "control_error";
            result_["control_error"] = error.what();
        }
        result_["target_duration_seconds"] = std::chrono::duration<double>(Clock::now() - started).count();
        return result_;
    }
};

json describe(const std::string& executable) {
    utsname os{};
    require(uname(&os) == 0, "os_identity_unavailable");
    return {{"platform", Platform}, {"control_transport", ControlTransport}, {"completion_policy", CompletionPolicy},
        {"receive_handle_bytes", sizeof(ReceiveHandle)},
        {"variant", Fixed ? "fixed" : "faulty"}, {"runner_sha256", sha256_file(executable)},
        {"source_manifest", json::parse(INTERLEAVE_SOURCE_MANIFEST)}, {"compiler", __VERSION__},
        {"system", os.sysname}, {"release", os.release}, {"architecture", os.machine},
        {"capabilities", {"registry", "gateway", "searched-restart-placement", "publisher-capture", "separate-processes"}}};
}
}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc > 1 && std::string(argv[1]) == "--worker") return worker(argc, argv);
        char* resolved = realpath(argv[0], nullptr);
        require(resolved != nullptr, "runner_path_unavailable");
        std::string executable(resolved); free(resolved);
        if (argc == 2 && std::string(argv[1]) == "--describe") {
            std::cout << describe(executable).dump() << '\n'; return 0;
        }
        if (argc == 3 && std::string(argv[1]) == "--digest") {
            std::cout << sha256_file(argv[2]) << '\n'; return 0;
        }
        require(argc == 2 && std::string(argv[1]) == "--serve", "use_serve_or_describe");
        signal(SIGTERM, interrupted); signal(SIGINT, interrupted);
        const json metadata = describe(executable);
        struct stat original{};
        require(stat(executable.c_str(), &original) == 0, "runner_identity_unavailable");
        std::string line;
        while (!Interrupted && std::getline(std::cin, line)) {
            json response{{"schema_version", 1}, {"request_id", nullptr}};
            try {
                require(line.size() <= 65536, "manifest_too_large");
                json request = json::parse(line);
                exact_keys(request, {"schema_version", "request_id", "command", "scenario", "contract", "trial_id",
                    "bound", "max_grants", "max_restarts", "restart_at", "constraints", "timeout_ms"});
                require(request.at("schema_version").is_number_integer() && request["schema_version"] == 1 &&
                        request.at("request_id").is_number_unsigned(), "unsupported_manifest_identity");
                response["request_id"] = request["request_id"];
                std::string command = request.at("command").get<std::string>();
                if (command == "describe" || command == "quit") {
                    require(request.size() == 3, "unexpected_command_fields");
                    response["metadata"] = metadata;
                } else {
                    require(command == "trial", "unsupported_command");
                    struct stat current{};
                    require(stat(executable.c_str(), &current) == 0 && current.st_ino == original.st_ino &&
                            current.st_dev == original.st_dev && current.st_size == original.st_size &&
                            current.st_mtim.tv_sec == original.st_mtim.tv_sec && current.st_mtim.tv_nsec == original.st_mtim.tv_nsec &&
                            current.st_ctim.tv_sec == original.st_ctim.tv_sec && current.st_ctim.tv_nsec == original.st_ctim.tv_nsec,
                            "runner_changed_during_session");
                    Trial trial(executable, request);
                    response["trial"] = trial.run();
                    response["trial"]["runner_sha256"] = metadata["runner_sha256"];
                    response["trial"]["source_manifest"] = metadata["source_manifest"];
                    response["trial"]["target"] = {{"system", metadata["system"]}, {"release", metadata["release"]},
                        {"architecture", metadata["architecture"]}, {"compiler", metadata["compiler"]}};
                }
                response["status"] = "ok";
                std::cout << response.dump() << std::endl;
                if (command == "quit") break;
            } catch (const std::exception&) {
                response["status"] = "error";
                response["error"] = "invalid_manifest_or_unavailable_trial";
                std::cout << response.dump() << std::endl;
            }
        }
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "interleave target runner failed: " << error.what() << '\n';
        return 2;
    }
}
