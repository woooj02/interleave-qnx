#pragma once

#include <algorithm>
#include <condition_variable>
#include <exception>
#include <functional>
#include <map>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>

namespace interleave {

struct Decision {
    int actor;
    std::string checkpoint;
    std::vector<int> enabled;
    std::vector<int> choices;
    int preemptions;
};

class Stopped : public std::exception {};

// A cooperative host adapter. QNX IPC is a separate target acceptance milestone.
// Predicates describe application readiness, not the adapter's own CV waiting.
class Checkpoints {
    struct Actor {
        bool waiting = false;
        bool permit = false;
        bool done = false;
        std::string checkpoint;
        std::function<bool()> enabled;
    };
    std::mutex mutex_;
    std::condition_variable changed_;
    std::vector<Actor> actors_;
    bool stopped_ = false;
    int running_ = -1;
    std::exception_ptr error_;

public:
    std::vector<Decision> decisions;
    std::string status = "complete";

    explicit Checkpoints(int actors) : actors_(static_cast<std::size_t>(actors)) {}

    void arrive(int actor, std::string checkpoint,
                std::function<bool()> enabled = [] { return true; }) {
        std::unique_lock<std::mutex> lock(mutex_);
        auto& state = actors_.at(static_cast<std::size_t>(actor));
        state.waiting = true;
        state.checkpoint = std::move(checkpoint);
        state.enabled = std::move(enabled);
        if (running_ == actor) running_ = -1;
        changed_.notify_all();
        changed_.wait(lock, [&] { return state.permit || stopped_; });
        if (stopped_) throw Stopped{};
        state.permit = false;
    }

    template <typename Function>
    std::thread actor(int id, Function function) {
        return std::thread([this, id, function] {
            try {
                function();
            } catch (const Stopped&) {
                // A bounded or invalid trial must release every held actor.
            } catch (...) {
                std::lock_guard<std::mutex> lock(mutex_);
                error_ = std::current_exception();
                stopped_ = true;
            }
            std::lock_guard<std::mutex> lock(mutex_);
            actors_.at(static_cast<std::size_t>(id)).done = true;
            actors_.at(static_cast<std::size_t>(id)).waiting = false;
            if (running_ == id) running_ = -1;
            changed_.notify_all();
        });
    }

    void run(const std::map<int, int>& constraints, int bound, int max_grants) {
        std::unique_lock<std::mutex> lock(mutex_);
        int previous = -1;
        int switches = 0;
        // Stabilize the first enabled set independently of thread arrival order.
        changed_.wait(lock, [&] {
            return stopped_ || std::all_of(actors_.begin(), actors_.end(),
                [](const Actor& a) { return a.waiting || a.done; });
        });
        while (!stopped_) {
            changed_.wait(lock, [&] { return stopped_ || running_ == -1; });
            if (stopped_) break;
            if (std::all_of(actors_.begin(), actors_.end(), [](const Actor& a) { return a.done; })) break;
            if (static_cast<int>(decisions.size()) >= max_grants) {
                status = "depth_exhausted";
                break;
            }
            std::vector<int> enabled;
            for (int id = 0; id < static_cast<int>(actors_.size()); ++id) {
                const auto& actor = actors_[static_cast<std::size_t>(id)];
                if (actor.waiting && !actor.done && actor.enabled()) enabled.push_back(id);
            }
            if (enabled.empty()) {
                status = "unsupported_block";
                break;
            }
            const bool previous_can_continue =
                std::find(enabled.begin(), enabled.end(), previous) != enabled.end();
            std::vector<int> choices;
            for (int id : enabled) {
                int cost = (previous_can_continue && id != previous) ? 1 : 0;
                if (switches + cost <= bound) choices.push_back(id);
            }
            int chosen = previous_can_continue ? previous : choices.front();
            const auto constraint = constraints.find(static_cast<int>(decisions.size()));
            if (constraint != constraints.end()) {
                chosen = constraint->second;
                if (std::find(choices.begin(), choices.end(), chosen) == choices.end()) {
                    status = "invalid_schedule";
                    break;
                }
            }
            if (previous_can_continue && chosen != previous) ++switches;
            auto& actor = actors_.at(static_cast<std::size_t>(chosen));
            decisions.push_back({chosen, actor.checkpoint, enabled, choices, switches});
            actor.waiting = false;
            actor.permit = true;
            running_ = chosen;
            previous = chosen;
            changed_.notify_all();
        }
        if (status == "complete" && !constraints.empty() &&
            constraints.rbegin()->first >= static_cast<int>(decisions.size())) {
            status = "invalid_schedule";
        }
        stopped_ = true;
        changed_.notify_all();
    }

    void rethrow_error() {
        if (error_) std::rethrow_exception(error_);
    }
};
}  // namespace interleave

