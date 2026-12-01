#include "harness.hpp"
#include "sampling.hpp"
#include "digest.hpp"
#include "coid_observer.hpp"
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
volatile sig_atomic_t Interrupted = 0;
void interrupted(int) { Interrupted = 1; }

json sample_json(const Frame& frame) {
    return {{"source_instance", frame.source}, {"sequence", frame.sequence},
            {"value", frame.value}, {"gateway_session", frame.session}};
}

void park(SharedState& state) {
    Lock lock(state);
    while (!state.worker_release) lock.wait();
}

int worker(int argc, char** argv, const Application& application) {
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
        application.run_worker(config, memory.state());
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
    const Application& application_;
    std::string executable_;
    const json request_;
    unsigned count_;
    bool coid_, notify_;
    std::uint64_t trial_;
    unsigned restarts_, restart_at_, bound_, depth_;
    Clock::time_point deadline_;
    Memory memory_;
    Server server_;
    std::array<Actor, 4> actors_;
    std::vector<Child> children_;
    std::map<unsigned, unsigned> constraints_;
    std::optional<Sampler> sampler_;
    int running_ = -1, previous_ = -1;
    unsigned preemptions_ = 0;
    bool handoff_ = false, wake_known_ = false;
    std::vector<unsigned> last_enabled_;
    bool restarted_ = false, observer_ready_ = false;
    json result_;
    pid_t coid_old_pid_ = 0, coid_new_pid_ = 0;
    int coid_old_channel_ = -1, coid_new_channel_ = -1, coid_original_ = -1;
    bool coid_setup_ = false;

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
        if (coid_) {
            require(kill(coid_old_pid_, SIGKILL) == 0, "endpoint_termination_failed");
            int status = reap(coid_old_pid_);
            require(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL, "endpoint_not_terminated_by_fault");
            coid_new_pid_ = spawn("coid-peer", {}, 2);
            {
                Lock lock(memory_.state());
                auto& state = memory_.state();
                state.coid_new_pid = coid_new_pid_; state.coid_dead = 1;
                while (!state.coid_new_ready) lock.wait();
                coid_new_channel_ = state.coid_new_channel;
            }
            // Wait for the replacement's shared-memory attachment before seal().
            // The notification/reconnector actors survive; previous_ is retained.
            result_["fault_decisions"].push_back({{"action", "restart"}, {"placement_grant", restart_at_},
                {"preemption_cost", 0}, {"retired_incarnation", 1}, {"replacement_incarnation", 2},
                {"terminated_pid", coid_old_pid_}, {"replacement_pid", coid_new_pid_}, {"signal", SIGKILL},
                {"retired_requests", json::array()}, {"role", "server_endpoint"}});
            result_["processes"]["replacement_endpoint"] = coid_new_pid_;
            result_["restarts"] = 1; restarted_ = true;
            return;
        }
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
        wake_known_ = false;  // a replacement process is new, not woken by the previous grant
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
        if (point == Point::CoidReceive) return state.coid_dead;
        // A wait is enabled once a pulse was sent, or once no write can follow.
        if (point == Point::NotifyWait) return state.notify_triggers > 0 || actors_[0].done;
        if (point == Point::CoidReconnect) return state.coid_armed && (!restarts_ || state.coid_dead);
        if (point == Point::InstallSession) return state.replied_session == actors_[actor].incarnation;
        if (point == Point::Capture) return state.requested_session == 2 || restarts_ == 0;
        if (point == Point::ForwardRead) {
            Sample sample{};
            return state.ready && (next_sample(state, sample) || state.publisher_done);
        }
        return true;
    }
    void connection_setup() {
#ifdef __QNXNTO__
        Lock lock(memory_.state());
        const auto& state = memory_.state();
        coid_original_ = state.coid_original; coid_old_channel_ = state.coid_old_channel;
        result_["observations"]["connection_before"] = connection_snapshot(actors_[0].pid, coid_original_);
        result_["observations"]["endpoint_before"] = endpoint_snapshot(coid_old_pid_, coid_old_channel_, 1);
        coid_setup_ = true;
#else
        throw std::runtime_error("connection_profile_requires_qnx");
#endif
    }
    void connection_result() {
#ifdef __QNXNTO__
        Lock lock(memory_.state());
        const auto& state = memory_.state();
        pid_t endpoint = restarts_ ? coid_new_pid_ : coid_old_pid_;
        int channel = restarts_ ? coid_new_channel_ : coid_old_channel_;
        int coid = restarts_ ? state.coid_replacement : coid_original_;
        auto& data = result_["observations"];
        data["connection_after"] = connection_snapshot(actors_[0].pid, coid);
        data["endpoint_after"] = endpoint_snapshot(endpoint, channel, restarts_ ? 2 : 1);
        data["owner_alive"] = kill(actors_[0].pid, 0) == 0;
        data["reconnection_completed"] = state.coid_reconnected != 0;
        data["notification"] = nullptr;
        if (restarts_) {
            require(state.coid_pulse_seen == 1, "kernel_notification_not_observed");
            data["notification"] = {{"code", state.coid_pulse_code}, {"coid", state.coid_pulse_value},
                {"query_return", state.coid_pulse_query}, {"after_reconnect", state.coid_after_reconnect != 0},
                {"detach_attempted", state.coid_detach_attempted != 0},
                {"detach_return", state.coid_detach_attempted ? json(state.coid_detach_return) : json(nullptr)},
                {"detach_errno", state.coid_detach_errno}};
        }
#else
        throw std::runtime_error("connection_profile_requires_qnx");
#endif
    }
    void notify_result() {
        Lock lock(memory_.state());
        const auto& state = memory_.state();
        static const char* outcomes[] = {"none", "read_first", "ready_on_arm", "pulse", "lost"};
        require(state.notify_outcome < 5, "notify_outcome_invalid");
        auto& data = result_["observations"];
        data["publication"] = {{"sequence", state.notify_published_sequence}, {"value", state.notify_published_value}};
        data["resource_manager"] = {{"writes", state.notify_writes}, {"empty_reads", state.notify_eagain_reads},
            {"arm_requests", state.notify_arm_requests}, {"writes_before_arm", state.notify_arm_samples},
            {"arm_reported_input", state.notify_arm_ready != 0}, {"pulses_triggered", state.notify_triggers},
            {"unread_at_end", state.notify_unread != 0}};
        data["reader"] = {{"outcome", outcomes[state.notify_outcome]}, {"pulse_received", state.notify_pulse_seen != 0},
            {"sequence", state.notify_received_sequence}, {"value", state.notify_received_value}};
    }
public:
    Trial(std::string executable, json request, const Application& application)
        : application_(application), executable_(std::move(executable)), request_(std::move(request)),
          count_(request_.at("scenario") == "gateway" ? 3u : 2u), coid_(request_.at("scenario") == "coid"),
          notify_(request_.at("scenario") == "notify"),
          trial_(request_.at("trial_id").get<std::uint64_t>()),
          restarts_(integer(request_.at("max_restarts"), 0, 1)), restart_at_(integer(request_.at("restart_at"), 0, 2)),
          bound_(integer(request_.at("bound"), 0, 2)), depth_(integer(request_.at("max_grants"), 1, 1000)),
          deadline_(Clock::now() + std::chrono::milliseconds(integer(request_.at("timeout_ms"), 100, 86400000))),
          memory_("/interleave-" + std::to_string(getpid()) + "-" + std::to_string(trial_), true) {
        require(request_.at("scenario") == "gateway" || request_.at("scenario") == "registry" || coid_ || notify_, "unsupported_scenario");
        require(request_.at("contract") == (coid_ ? "live-connection" : notify_ ? "notified-delivery" :
                count_ == 3 ? "fresh-only" : "rollback-complete"), "unsupported_contract");
#ifndef __QNXNTO__
        require(!coid_, "connection_profile_requires_qnx");
        require(!notify_, "notify_profile_requires_qnx");
#endif
        require(!notify_ || restarts_ == 0, "notify_cannot_restart");
        require(!coid_ || restart_at_ <= 1, "unsupported_connection_fault_placement");
        require(request_.at("scenario") != "registry" || restarts_ == 0, "registry_cannot_restart");
        require(trial_ > 0 && request_.at("trial_id").is_number_unsigned(), "invalid_trial_identity");
        require(request_.at("constraints").is_object(), "invalid_constraints");
        if (request_.contains("sampling_seed")) {
            require(request_["sampling_seed"].is_number_unsigned() && request_["constraints"].empty(),
                    "invalid_sampling_manifest");
            sampler_.emplace(request_["sampling_seed"].get<std::uint64_t>());
        }
        if (request_.contains("completion_policy")) {
            require(request_["completion_policy"] == CompletionPolicy || request_["completion_policy"] == HandoffPolicy,
                    "unsupported_completion_policy");
            require(!sampler_, "invalid_sampling_manifest");
            handoff_ = request_["completion_policy"] == HandoffPolicy;
        }
        for (auto item = request_["constraints"].begin(); item != request_["constraints"].end(); ++item) {
            unsigned index = static_cast<unsigned>(std::stoul(item.key()));
            require(std::to_string(index) == item.key() && index < depth_, "invalid_constraint_index");
            constraints_.emplace(index, static_cast<unsigned>(integer(item.value(), 0, static_cast<int>(count_ - 1))));
        }
        result_ = {{"schema_version", 1}, {"platform", Platform}, {"control_transport", ControlTransport},
            {"scenario", request_["scenario"]}, {"variant", application_.variant}, {"status", "complete"},
            {"trial_id", trial_}, {"completion_policy", handoff_ ? HandoffPolicy : CompletionPolicy}, {"restart_kind", "process"},
            {"restarts", 0}, {"fault_decisions", json::array()}, {"decisions", json::array()},
            {"observations", {{"publications", json::array()}, {"publisher_boundaries", json::array()},
                               {"consumer_samples", json::array()}}},
            {"consumer_execution", "separate observer process; synchronous data acknowledgement within a forwarder grant"}};
        if (coid_) {
            result_["observations"] = json::object();
            result_["consumer_execution"] = "separate coordinator queries the manager's kernel connection table and probes the server endpoint";
        }
        if (notify_) {
            result_["observations"] = json::object();
            result_["consumer_execution"] = "separate QNX resource manager process serves read, write and ionotify; reader receives its registered pulse";
        }
        if (sampler_) {
            result_["completion_policy"] = SamplingPolicy;
            result_["sampling_seed"] = request_["sampling_seed"];
        }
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
            if (coid_) {
                coid_old_pid_ = spawn("coid-peer", {}, 1);
                { Lock lock(memory_.state()); memory_.state().coid_old_pid = coid_old_pid_; }
                result_["processes"]["initial_endpoint"] = coid_old_pid_;
                result_["processes"]["connection_manager"] = spawn("coid-manager", {0, 1}, 1);
            } else if (notify_) {
                result_["processes"]["resource_manager"] = spawn("imu-resmgr", {}, 1);
                { Lock lock(memory_.state()); while (!memory_.state().notify_ready) lock.wait(); }
                result_["processes"]["publisher"] = spawn("imu-publisher", {0}, 1);
                result_["processes"]["reader"] = spawn("imu-reader", {1}, 1);
            } else if (count_ == 3) {
                result_["processes"]["consumer"] = spawn("consumer", {3}, 1);
                result_["processes"]["publisher"] = spawn("publisher", {2}, 1);
                result_["processes"]["initial_gateway"] = spawn("gateway", {0, 1}, 1);
            } else {
                restarts_ = 0;
                result_["processes"]["registry"] = spawn("registry", {0, 1}, 1);
            }
            while (true) {
                while (!stable()) receive();
                if (coid_ && !coid_setup_) connection_setup();
                // No future reattachment after this point; mappings survive the
                // unlink and disappear even if the coordinator subsequently dies.
                if ((!coid_ && count_ == 2) || restarts_ == 0 || restarted_) memory_.seal();
                if (finished()) break;
                if (result_["decisions"].size() >= depth_) { result_["status"] = "depth_exhausted"; break; }
                if ((count_ == 3 || coid_) && restarts_ && !restarted_ && result_["decisions"].size() == restart_at_) {
                    restart(); continue;
                }
                std::vector<unsigned> enabled_actors, choices;
                for (unsigned actor = 0; actor < count_; ++actor) if (enabled(actor)) enabled_actors.push_back(actor);
                if (enabled_actors.empty()) { result_["status"] = "unsupported_block"; break; }
                bool previous_enabled = previous_ >= 0 && std::find(enabled_actors.begin(), enabled_actors.end(),
                                                                 static_cast<unsigned>(previous_)) != enabled_actors.end();
                // Woken: runnable now, not runnable at the previous decision, and not the actor that just ran.
                std::vector<unsigned> woken;
                if (handoff_ && wake_known_)
                    for (unsigned actor : enabled_actors)
                        if (static_cast<int>(actor) != previous_ &&
                            std::find(last_enabled_.begin(), last_enabled_.end(), actor) == last_enabled_.end())
                            woken.push_back(actor);
                auto is_woken = [&](unsigned actor) { return std::find(woken.begin(), woken.end(), actor) != woken.end(); };
                auto switch_cost = [&](unsigned actor) {
                    return previous_enabled && actor != static_cast<unsigned>(previous_) && !is_woken(actor) ? 1u : 0u;
                };
                for (unsigned actor : enabled_actors)
                    if (preemptions_ + switch_cost(actor) <= bound_) choices.push_back(actor);
                unsigned chosen = !woken.empty() ? woken.front() : previous_enabled ? static_cast<unsigned>(previous_) : choices.front();
                if (sampler_) chosen = choices[sampler_->index(static_cast<unsigned>(choices.size()))];
                auto constraint = constraints_.find(static_cast<unsigned>(result_["decisions"].size()));
                if (constraint != constraints_.end()) {
                    chosen = constraint->second;
                    if (std::find(choices.begin(), choices.end(), chosen) == choices.end()) {
                        result_["status"] = "invalid_schedule"; break;
                    }
                }
                preemptions_ += switch_cost(chosen);
                Received received = *actors_[chosen].pending;
                server_.reply(received);
                result_["decisions"].push_back({{"actor", chosen}, {"checkpoint", point_name(received.frame.point)},
                    {"receive_handle", static_cast<std::uint64_t>(received.handle)},
                    {"incarnation", received.frame.incarnation}, {"occurrence", received.frame.occurrence},
                    {"enabled", enabled_actors}, {"choices", choices}, {"preemptions", preemptions_},
                    {"selection", sampler_ ? "random_policy" : constraint == constraints_.end() ? "completion_policy" : "constraint"}});
                if (handoff_) result_["decisions"].back()["woken"] = woken;
                last_enabled_ = enabled_actors; wake_known_ = true;
                actors_[chosen].pending.reset();
                running_ = previous_ = static_cast<int>(chosen);
            }
            if (result_["status"] == "complete") {
                if (coid_) connection_result();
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
#ifdef __QNXNTO__
                if (coid_) require(peer_request(restarts_ ? coid_new_pid_ : coid_old_pid_,
                    restarts_ ? coid_new_channel_ : coid_old_channel_, -1) == (restarts_ ? 2 : 1), "endpoint_shutdown_failed");
#endif
                for (auto& child : children_) if (!child.reaped) {
                    int status = reap(child.pid);
                    require(WIFEXITED(status) && WEXITSTATUS(status) == 0, "worker_failed");
                }
                if (notify_) notify_result();
                if (count_ == 2 && !coid_ && !notify_) {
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

json describe(const std::string& executable, const Application& application) {
    utsname os{};
    require(uname(&os) == 0, "os_identity_unavailable");
    return {{"platform", Platform}, {"control_transport", ControlTransport}, {"completion_policy", CompletionPolicy},
        {"receive_handle_bytes", sizeof(ReceiveHandle)},
        {"variant", application.variant}, {"application", application.name}, {"harness_api_version", HarnessApiVersion}, {"runner_sha256", sha256_file(executable)},
        {"source_manifest", json::parse(application.source_manifest)}, {"compiler", __VERSION__},
        {"system", os.sysname}, {"release", os.release}, {"architecture", os.machine},
        {"profiles", application.profiles}, {"sampling_policy", SamplingPolicy},
        {"completion_policies", {CompletionPolicy, HandoffPolicy}},
        {"capabilities", {"checkpoint-control", "separate-processes", "seeded-eligible-actor-sampling"}}};
}
}  // namespace

int interleave::process::run_application(int argc, char** argv, const Application& application) {
    try {
        require(application.api_version == HarnessApiVersion && application.run_worker &&
                application.name && application.name[0] && application.variant && application.source_manifest &&
                (std::string(application.variant) == "faulty" || std::string(application.variant) == "fixed") &&
                application.profiles > 0 && !(application.profiles & ~(RegistryProfile | GatewayProfile | CoidProfile | NotifyProfile)),
                "invalid_application_descriptor");
        require(json::parse(application.source_manifest).is_object(), "invalid_application_provenance");
        if (argc > 1 && std::string(argv[1]) == "--worker") return worker(argc, argv, application);
        char* resolved = realpath(argv[0], nullptr);
        require(resolved != nullptr, "runner_path_unavailable");
        std::string executable(resolved); free(resolved);
        if (argc == 2 && std::string(argv[1]) == "--describe") {
            std::cout << describe(executable, application).dump() << '\n'; return 0;
        }
        if (argc == 3 && std::string(argv[1]) == "--digest") {
            std::cout << sha256_file(argv[2]) << '\n'; return 0;
        }
        require(argc == 2 && std::string(argv[1]) == "--serve", "use_serve_or_describe");
        signal(SIGTERM, interrupted); signal(SIGINT, interrupted);
        const json metadata = describe(executable, application);
        struct stat original{};
        require(stat(executable.c_str(), &original) == 0, "runner_identity_unavailable");
        std::string line;
        while (!Interrupted && std::getline(std::cin, line)) {
            json response{{"schema_version", 1}, {"request_id", nullptr}};
            try {
                require(line.size() <= 65536, "manifest_too_large");
                json request = json::parse(line);
                exact_keys(request, {"schema_version", "request_id", "command", "scenario", "contract", "trial_id",
                    "bound", "max_grants", "max_restarts", "restart_at", "constraints", "timeout_ms", "sampling_seed",
                    "completion_policy"});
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
                    require((request.at("scenario") == "registry" && (application.profiles & RegistryProfile)) ||
                            (request.at("scenario") == "gateway" && (application.profiles & GatewayProfile)) ||
                            (request.at("scenario") == "coid" && (application.profiles & CoidProfile)) ||
                            (request.at("scenario") == "notify" && (application.profiles & NotifyProfile)),
                            "unsupported_application_profile");
                    Trial trial(executable, request, application);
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
