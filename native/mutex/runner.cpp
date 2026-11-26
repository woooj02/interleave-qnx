#include "wire.h"
#include "fingerprint.hpp"
#include <nlohmann/json.hpp>
#include <algorithm>
#include <array>
#include <chrono>
#include <cstddef>
#include <cstring>
#include <devctl.h>
#include <dirent.h>
#include <fcntl.h>
#include <iostream>
#include <map>
#include <optional>
#include <pthread.h>
#include <set>
#include <signal.h>
#include <spawn.h>
#include <sys/neutrino.h>
#include <sys/procfs.h>
#include <sys/resource.h>
#include <sys/states.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <thread>
#include <unistd.h>
using json=nlohmann::json;
using Clock=std::chrono::steady_clock;
using interleave::mutex_adapter::sha256_file;
static_assert(sizeof(rcvid_t)==8,"QNX 8 receive handles must not be truncated");
static_assert(sizeof(void*)==8 && EDEADLK==45 && EBUSY==16,"Unsupported QNX mutex ABI");
static volatile sig_atomic_t interrupted=0;
static void stop(int) { interrupted=1; }
static void require(bool ok,const char* message) { if (!ok) throw std::runtime_error(message); }
static int number(const json& j,int low,int high) {
    require(j.is_number_integer(),"integer_required");
    auto n=j.get<int64_t>(); require(n>=low && n<=high,"integer_out_of_range"); return int(n);
}
static void keys(const json& j,std::set<std::string> allowed) {
    require(j.is_object(),"object_required");
    for (auto i=j.begin();i!=j.end();++i) require(allowed.count(i.key()),"unknown_field");
}
static std::string path(const json& j) {
    require(j.is_string(),"path_required"); auto s=j.get<std::string>();
    require(!s.empty() && s[0]=='/' && s.size()<2048 && s.find_first_of("\r\n") == std::string::npos && s.find('\0')==std::string::npos,"invalid_path");
    return s;
}
static const char* operation(unsigned op) {
    switch(op) {case IM_LOCK:return "lock";case IM_TRY:return "try";case IM_UNLOCK:return "unlock";
    case IM_INIT:return "init";case IM_DESTROY:return "destroy";default:return "none";}
}
static std::string captured_output(const std::string& path) {
    int fd=open(path.c_str(),O_RDONLY);if(fd<0)return {};
    auto size=lseek(fd,0,SEEK_END);if(size<0){close(fd);return {};}
    lseek(fd,size>8192?size-8192:0,SEEK_SET);char data[8192];
    ssize_t n;do {n=read(fd,data,sizeof(data));} while(n<0 && errno==EINTR);
    close(fd);return n>0?std::string(data,size_t(n)):std::string{};
}
struct Configuration {
    std::string program,preload; std::vector<std::string> arguments; std::vector<int> failure_exits; unsigned workers;
    explicit Configuration(const json& j) {
        keys(j,{"program","preload","arguments","workers","failure_exits"});
        program=path(j.at("program")); preload=path(j.at("preload"));
        workers=unsigned(number(j.at("workers"),1,IM_WORKERS));
        require(j.at("arguments").is_array() && j.at("arguments").size()<=16,"invalid_arguments");
        for (auto& a:j.at("arguments")) {
            require(a.is_string(),"string_argument_required"); auto s=a.get<std::string>();
            require(s.size()<=1024 && s.find('\0')==std::string::npos,"invalid_argument"); arguments.push_back(s);
        }
        require(j.at("failure_exits").is_array() && j.at("failure_exits").size()<=16,"invalid_failure_exits");
        for(auto& value:j.at("failure_exits")) {int code=number(value,1,125);
            require(std::find(failure_exits.begin(),failure_exits.end(),code)==failure_exits.end(),"duplicate_failure_exit");failure_exits.push_back(code);}
        std::sort(failure_exits.begin(),failure_exits.end());
    }
    json identity(const std::string& self) const {
        return {{"application",sha256_file(program)},{"preload",sha256_file(preload)},
                {"coordinator",sha256_file(self)},{"workers",workers},{"arguments",arguments},{"failure_exits",failure_exits}};
    }
};
static void remove_directory(const std::string& name,unsigned depth=0) {
    if (depth>8) return;
    DIR* dir=opendir(name.c_str()); if (!dir) return;
    unsigned count=0; struct dirent* entry;
    while ((entry=readdir(dir)) && ++count<=4096) {
        if (!strcmp(entry->d_name,".") || !strcmp(entry->d_name,"..")) continue;
        auto child=name+"/"+entry->d_name; struct stat s{};
        if (lstat(child.c_str(),&s)) continue;
        if (S_ISDIR(s.st_mode)) remove_directory(child,depth+1); else unlink(child.c_str());
    }
    closedir(dir); rmdir(name.c_str());
}
struct Received { im_frame frame{}; rcvid_t handle=-1; };
struct Actor { uint64_t tid=0,sequence=0,occurrence=0,cpp_calls=0; bool started=false,done=false; std::optional<Received> pending,start_request; };
struct Mutex { unsigned id=0,kind=0,depth=0; int owner=-1; uint64_t acquired=0; bool live=true; };

class Trial {
    Clock::time_point began=Clock::now();
    Configuration config; std::string self,directory; json expected,events=json::array(),decisions=json::array();
    int channel=-1,process=-1; pid_t child=-1; bool reaped=false,hello=false,activated=false; int exit_status=0;
    std::optional<Received> main_ready;
    std::array<Actor,IM_WORKERS> actors{}; std::map<uint64_t,Mutex> mutexes;
    std::map<unsigned,unsigned> constraints; unsigned bound,max_grants,preemptions=0,next_resource=0,acquisitions=0; int previous=-1;
    uint64_t nonce; Clock::time_point deadline; json confirmations=json::array();
    std::vector<unsigned> found_cycle; std::string classification;
    void trace(const char* kind,const im_frame& f) {
        events.push_back({{"kind",kind},{"actor",f.actor},{"tid",f.tid},{"sequence",f.sequence},
            {"occurrence",f.occurrence},{"operation",operation(f.operation)},{"address",f.address},
            {"mutex_kind",f.mutex_kind},{"initial_owner",f.initial_owner},{"result",f.result},
            {"origin",f.origin},{"cpp_calls",f.cpp_calls}});
    }
    Received receive(unsigned wait_ms=100) {
        require(!interrupted && Clock::now()<deadline,"trial_timeout_or_interrupted");
        uint64_t timeout=uint64_t(wait_ms)*1000000;
        require(TimerTimeout(CLOCK_MONOTONIC,_NTO_TIMEOUT_RECEIVE,nullptr,&timeout,nullptr)==0,"receive_timer_failed");
        Received r; _msg_info info{};
        r.handle=MsgReceive(channel,&r.frame,sizeof(r.frame),&info);
        if (r.handle<0 && errno==ETIMEDOUT) return r;
        require(r.handle>0,"receive_failed_or_pulse");
        require(size_t(info.msglen)==sizeof(im_frame) && size_t(info.srcmsglen)==sizeof(im_frame) &&
                info.pid==child && uint64_t(info.tid)==r.frame.tid &&
                r.frame.version==IM_VERSION && r.frame.nonce==nonce && r.frame.origin<=1,"message_identity_mismatch");
        return r;
    }
    void reply(const Received& r) {
        im_reply grant{}; grant.identity=r.frame; grant.allowed=1;
        require(MsgReply(r.handle,0,&grant,sizeof(grant))==0,"reply_failed_rcvid_retired");
    }
    void accept(const Received& r) {
        const auto& f=r.frame;
        if (f.kind==IM_UNSUPPORTED) {trace("unsupported",f); throw std::runtime_error("unsupported_api_or_main_activity_code_"+std::to_string(f.operation));}
        if (f.kind==IM_HELLO) {
            require(!hello && f.actor==IM_MAIN && f.tid==1 && !f.sequence && !f.origin && !f.cpp_calls,"invalid_hello");
            hello=true; trace("hello",f); reply(r); return;
        }
        if (f.kind==IM_MAIN_READY) {
            require(hello && !main_ready && f.actor==IM_MAIN && f.tid==1 && f.sequence==1 && !f.occurrence && !f.origin && !f.cpp_calls,"invalid_main_ready");
            main_ready=r; trace("main_ready",f); activate(); return;
        }
        require(hello && f.actor<config.workers,"unregistered_actor");
        auto& actor=actors[f.actor];
        require(f.sequence==actor.sequence++,"actor_sequence_mismatch");
        if (f.kind==IM_START) {
            require(!actor.started && !f.occurrence && !f.sequence && !f.origin && !f.cpp_calls,"invalid_start");
            for (auto& a:actors) require(a.tid!=f.tid,"reused_actor_tid");
            actor.started=true; actor.tid=f.tid; actor.start_request=r; trace("start",f); activate(); return;
        }
        require(actor.started && !actor.done && actor.tid==f.tid && !actor.pending,"actor_state_mismatch");
        require(f.cpp_calls==actor.cpp_calls+(f.kind==IM_REQUEST?f.origin:0),"cpp_api_coverage_mismatch");
        if (f.kind==IM_DONE) {
            require(f.occurrence==actor.occurrence && !f.origin,"done_occurrence_mismatch");
            for (auto& pair:mutexes) require(pair.second.owner!=int(f.actor),"worker_returned_owning_mutex");
            actor.done=true; trace("done",f); reply(r); return;
        }
        require(f.kind==IM_REQUEST && f.operation>=IM_LOCK && f.operation<=IM_DESTROY && f.address &&
                f.mutex_kind<=2 && f.occurrence==++actor.occurrence,"invalid_request");
        require(!f.origin || f.operation<=IM_UNLOCK,"invalid_cpp_operation");
        actor.cpp_calls=f.cpp_calls;
        actor.pending=r; trace("request",f);
    }
    void activate() {
        if (activated || !main_ready) return;
        for(unsigned i=0;i<config.workers;++i) if(!actors[i].started) return;
        for(unsigned i=0;i<config.workers;++i) {reply(*actors[i].start_request);actors[i].start_request.reset();}
        activated=true;
    }
    bool all_done() const { for (unsigned i=0;i<config.workers;++i) if (!actors[i].done) return false; return true; }
    bool quiescent() const {
        if (!activated) return false;
        for (unsigned i=0;i<config.workers;++i) if (!actors[i].started || (!actors[i].done && !actors[i].pending)) return false;
        return true;
    }
    void settle() {
        while (!quiescent()) {
            auto r=receive(); if (r.handle>0) accept(r);
            if (waitpid(child,&exit_status,WNOHANG)==child) { reaped=true; require(all_done(),"application_exited_before_workers_completed"); }
        }
        /* Resource numbering depends on controlled actor order, not arrival order. */
        for (unsigned i=0;i<config.workers;++i) if (actors[i].pending) {
            auto& f=actors[i].pending->frame; auto it=mutexes.find(f.address);
            if (it==mutexes.end() || !it->second.live) {
                require(f.operation==IM_INIT || f.initial_owner==_NTO_SYNC_MUTEX_FREE ||
                        f.initial_owner==_NTO_SYNC_INITIALIZER,"unobserved_initial_mutex_owner");
                mutexes[f.address]=Mutex{next_resource++,f.mutex_kind,0,-1,0,true};
            } else if (f.operation!=IM_INIT) require(it->second.kind==f.mutex_kind,"mutex_type_changed_without_lifecycle");
        }
    }
    std::vector<unsigned> enabled() const {
        std::vector<unsigned> result;
        for (unsigned i=0;i<config.workers;++i) if (actors[i].pending) {
            auto& f=actors[i].pending->frame; auto& m=mutexes.at(f.address);
            if (f.operation!=IM_LOCK || m.owner<0 || (m.owner==int(i) && m.kind==0)) result.push_back(i);
        }
        return result;
    }
    std::vector<unsigned> cycle() const {
        for (unsigned start=0;start<config.workers;++start) {
            std::vector<unsigned> chain; int actor=int(start);
            while (actor>=0 && actors[unsigned(actor)].pending) {
                auto at=std::find(chain.begin(),chain.end(),unsigned(actor));
                if (at!=chain.end()) {std::vector<unsigned> result(at,chain.end());
                    auto first=std::min_element(result.begin(),result.end()); std::rotate(result.begin(),first,result.end()); return result;}
                chain.push_back(unsigned(actor)); auto& f=actors[unsigned(actor)].pending->frame;
                if (f.operation!=IM_LOCK) break;
                auto& m=mutexes.at(f.address);
                if (m.owner==actor && m.kind==0) break;
                actor=m.owner;
            }
        }
        return {};
    }
    json cycle_description() const {
        json result=json::array();
        for (auto i:found_cycle) { auto& f=actors[i].pending->frame; auto& m=mutexes.at(f.address);
            result.push_back({{"actor",i},{"occurrence",f.occurrence},{"owner",m.owner},
                {"owner_acquisition",m.acquired},{"resource",m.id},{"address",f.address},{"mutex_kind",m.kind}}); }
        return result;
    }
    void confirm_cycle() {
        for (auto i:found_cycle) {auto& r=*actors[i].pending; trace("diagnostic_release",r.frame); reply(r);}
        std::set<unsigned> rejected;
        while (Clock::now()<deadline) {
            json snapshots=json::array(); unsigned blocked=0;
            for (auto i:found_cycle) {
                auto& f=actors[i].pending->frame;
                procfs_status s{}; s.tid=f.tid;
                int code=devctl(process,DCMD_PROC_TIDSTATUS,&s,sizeof(s),nullptr);
                uint64_t wanted=f.address+offsetof(pthread_mutex_t,__owner);
                bool ok=!code && s.pid==child && uint64_t(s.tid)==f.tid && s.state==STATE_MUTEX && uint64_t(s.blocked.sync.id)==wanted;
                blocked+=ok;
                snapshots.push_back({{"actor",i},{"tid",f.tid},{"returned_tid",s.tid},{"pid_matches",s.pid==child},
                    {"devctl_error",code},{"mutex_state",s.state==STATE_MUTEX},{"expected_object",wanted},
                    {"kernel_object",uint64_t(s.blocked.sync.id)},{"matched",ok}});
            }
            if (blocked==found_cycle.size()) {confirmations=snapshots; classification="kernel-mutex-wait-cycle"; return;}
            if (found_cycle.size()==1 && rejected.count(found_cycle[0])) {classification="native-rejected-nonrecursive-reentry"; return;}
            auto r=receive(5);
            if (r.handle>0) {
                auto& f=r.frame;
                require(f.actor<config.workers && std::find(found_cycle.begin(),found_cycle.end(),f.actor)!=found_cycle.end(),"unexpected_diagnostic_sender");
                auto& a=actors[f.actor]; auto& request=a.pending->frame;
                require(f.kind==IM_ACK && f.tid==a.tid && f.sequence==a.sequence++ &&
                        f.occurrence==request.occurrence && f.address==request.address && f.operation==IM_LOCK &&
                        f.origin==request.origin && f.cpp_calls==a.cpp_calls,"diagnostic_ack_mismatch");
                trace("diagnostic_ack",f);
                require(found_cycle.size()==1 && f.result==EDEADLK && mutexes.at(f.address).owner==int(f.actor),"kernel_cycle_not_confirmed");
                rejected.insert(f.actor); confirmations.push_back({{"actor",f.actor},{"native_error",f.result},{"is_EDEADLK",true}});
                /* This reply handle is deliberately retained until trial teardown. */
            }
        }
        throw std::runtime_error("kernel_confirmation_timeout");
    }
    void grant(unsigned actor) {
        auto request=*actors[actor].pending; auto f=request.frame; auto& m=mutexes.at(f.address);
        if (f.operation==IM_UNLOCK) require(m.owner==int(actor) && m.depth,"unlock_without_observed_owner");
        if (f.operation==IM_INIT || f.operation==IM_DESTROY) require(m.owner<0,"lifecycle_while_owned");
        trace("grant",f); reply(request); actors[actor].pending.reset();
        for (;;) {
            auto r=receive(); if (r.handle<0) continue;
            if (r.frame.kind!=IM_ACK) {accept(r); continue;}
            auto& a=actors[actor]; auto& ack=r.frame;
            require(ack.actor==actor && ack.tid==a.tid && ack.sequence==a.sequence++ && ack.occurrence==f.occurrence &&
                    ack.address==f.address && ack.operation==f.operation && ack.origin==f.origin &&
                    ack.cpp_calls==a.cpp_calls,"ack_identity_mismatch");
            trace("ack",ack);
            int expected_result=(f.operation==IM_TRY && m.owner>=0 && !(m.owner==int(actor) && m.kind==0))?EBUSY:0;
            require(ack.result==expected_result,"unexpected_native_mutex_result");
            if (!ack.result) {
                if (f.operation==IM_LOCK || f.operation==IM_TRY) {
                    require(m.owner<0 || (m.owner==int(actor) && m.kind==0),"acquisition_model_mismatch");
                    m.owner=int(actor); ++m.depth; ++acquisitions; if (m.depth==1) m.acquired=f.occurrence;
                } else if (f.operation==IM_UNLOCK) {if (!--m.depth) {m.owner=-1;m.acquired=0;}}
                else if (f.operation==IM_INIT) {m=Mutex{next_resource++,f.mutex_kind,0,-1,0,true};}
                else m.live=false;
            }
            reply(r); return;
        }
    }
public:
    Trial(const json& request,const std::string& executable):config(request.at("configuration")),self(executable),expected(request.at("identity")) {
        bound=unsigned(number(request.at("bound"),0,2)); max_grants=unsigned(number(request.at("max_grants"),1,1000));
        auto timeout=number(request.at("timeout_ms"),100,60000); deadline=began+std::chrono::milliseconds(timeout);
        require(request.at("nonce").is_number_unsigned(),"unsigned_nonce_required"); nonce=request.at("nonce").get<uint64_t>(); require(nonce,"nonce_required");
        require(request.at("constraints").is_object(),"constraints_required");
        for (auto i=request.at("constraints").begin();i!=request.at("constraints").end();++i) {
            size_t end=0; auto index=std::stoul(i.key(),&end);
            require(end==i.key().size() && std::to_string(index)==i.key() && index<max_grants,"invalid_constraint_index");
            constraints[unsigned(index)]=unsigned(number(i.value(),0,int(config.workers)-1));
        }
        require(expected==config.identity(self),"binary_identity_changed");
    }
    ~Trial() {
        if (child>0 && !reaped) {kill(-child,SIGKILL);kill(child,SIGKILL);while(waitpid(child,&exit_status,0)<0 && errno==EINTR){} }
        if (process>=0) close(process);
        if (channel>=0) ChannelDestroy(channel);
        if (!directory.empty()) remove_directory(directory);
    }
    json run() {
        json result={{"schema_version",1},{"platform","qnx"},{"scenario","mutex"},{"status","inconclusive"},
            {"completion_policy","continue_enabled_else_lowest_v1"},{"restarts",0},{"identity",expected}};
        try {
            char pattern[]="/tmp/interleave-mutex-XXXXXX"; char* name=mkdtemp(pattern); require(name,"trial_directory_failed");directory=name;
            channel=ChannelCreate(0); require(channel>=0,"channel_create_failed");
            std::vector<std::string> env={"LD_PRELOAD="+config.preload,"INTERLEAVE_MUTEX_SERVER="+std::to_string(getpid()),
                "INTERLEAVE_MUTEX_CHANNEL="+std::to_string(channel),"INTERLEAVE_MUTEX_NONCE="+std::to_string(nonce),
                "INTERLEAVE_MUTEX_WORKERS="+std::to_string(config.workers),"INTERLEAVE_MUTEX_APPLICATION="+config.program,
                "PATH=/proc/boot:/bin:/usr/bin"};
            std::vector<char*> environment;for(auto& value:env) environment.push_back(value.data());environment.push_back(nullptr);
            std::vector<std::string> args={config.program};for(auto a:config.arguments) args.push_back(a=="{trial_dir}"?directory:a);
            std::vector<char*> argv;for(auto& a:args) argv.push_back(a.data());argv.push_back(nullptr);
            posix_spawn_file_actions_t actions;posix_spawn_file_actions_init(&actions);
            posix_spawn_file_actions_addopen(&actions,0,"/dev/null",O_RDONLY,0);
            posix_spawn_file_actions_addopen(&actions,1,(directory+"/stdout").c_str(),O_WRONLY|O_CREAT|O_TRUNC,0600);
            posix_spawn_file_actions_addopen(&actions,2,(directory+"/stderr").c_str(),O_WRONLY|O_CREAT|O_TRUNC,0600);
            posix_spawnattr_t attr;posix_spawnattr_init(&attr);posix_spawnattr_setpgroup(&attr,0);
            posix_spawnattr_setflags(&attr,POSIX_SPAWN_SETPGROUP);
            int code=posix_spawn(&child,config.program.c_str(),&actions,&attr,argv.data(),environment.data());
            posix_spawnattr_destroy(&attr);posix_spawn_file_actions_destroy(&actions);require(!code,"spawn_failed");
            process=open(("/proc/"+std::to_string(child)+"/as").c_str(),O_RDONLY);require(process>=0,"owned_process_inspection_failed");
            for (;;) {
                settle(); if (all_done()) {require(main_ready.has_value(),"main_not_parked");trace("main_release",main_ready->frame);reply(*main_ready);main_ready.reset();break;}
                found_cycle=cycle(); if (!found_cycle.empty()) {auto description=cycle_description();confirm_cycle();result["cycle"]=description;break;}
                auto runnable=enabled();require(!runnable.empty(),"blocked_without_supported_cycle");
                bool previous_enabled=std::find(runnable.begin(),runnable.end(),unsigned(previous))!=runnable.end();
                std::vector<unsigned> choices;
                for (auto actor:runnable) if (preemptions+(previous_enabled && previous!=int(actor))<=bound) choices.push_back(actor);
                require(!choices.empty(),"preemption_bound_exhausted");
                auto index=unsigned(decisions.size());require(index<max_grants,"depth_exhausted");
                unsigned actor=previous_enabled?unsigned(previous):choices.front();
                if (constraints.count(index)) actor=constraints.at(index);
                require(std::find(choices.begin(),choices.end(),actor)!=choices.end(),"invalid_schedule");
                preemptions+=previous_enabled && previous!=int(actor);previous=int(actor);
                auto& f=actors[actor].pending->frame;
                decisions.push_back({{"actor",actor},{"choices",choices},{"enabled",runnable},{"preemptions",preemptions},
                    {"occurrence",f.occurrence},{"operation",operation(f.operation)},{"resource",mutexes.at(f.address).id},
                    {"origin",f.origin}});
                grant(actor);
            }
            require(constraints.empty() || constraints.rbegin()->first<decisions.size(),"unconsumed_constraints");
            require(acquisitions>0,"no_observed_mutex_acquisition");
            if (found_cycle.empty()) {
                while (!reaped && Clock::now()<deadline) {
                    if (waitpid(child,&exit_status,WNOHANG)==child) {reaped=true;break;}
                    auto r=receive(5);if(r.handle>0) accept(r);
                }
                require(reaped && WIFEXITED(exit_status),"application_exit_not_normal");
                int code=WEXITSTATUS(exit_status);
                require(code==0 || std::find(config.failure_exits.begin(),config.failure_exits.end(),code)!=config.failure_exits.end(),"undeclared_application_exit");
                result["application_exit"]=code;
                if(code) classification="declared-test-exit";
            }
            require(expected==config.identity(self),"binary_identity_changed_during_trial");
            require(Clock::now()<deadline,"trial_timeout");
            result["status"]="complete";
        } catch (const std::exception& error) {result["reason"]=error.what();}
        result["events"]=events;result["decisions"]=decisions;result["confirmations"]=confirmations;
        result["classification"]=classification;result["workers"]=config.workers;result["observations"]=json::object();
        result["mutex_owner_offset"]=offsetof(pthread_mutex_t,__owner);
        result["observed_acquisitions"]=acquisitions;
        result["startup_policy"]=IM_STARTUP_POLICY;
        result["interception_scope"]=IM_SCOPE_POLICY;
        result["application_stdout"]=captured_output(directory+"/stdout");
        result["application_stderr"]=captured_output(directory+"/stderr");
        result["target_seconds"]=std::chrono::duration<double>(Clock::now()-began).count();
        return result;
    }
};

int main(int argc,char** argv) {
    if(argc!=2 || strcmp(argv[1],"--serve")) return 2;
    signal(SIGTERM,stop);signal(SIGINT,stop); struct rlimit core{0,0};setrlimit(RLIMIT_CORE,&core);
    char resolved[4096];if(!realpath(argv[0],resolved)) return 2;std::string self=resolved;
    std::string line;
    while(!interrupted && std::getline(std::cin,line)) {
        json response={{"schema_version",1},{"request_id",0},{"status","error"}};
        try {
            require(line.size()<=65536,"request_too_large");auto r=json::parse(line);keys(r,{"schema_version","request_id","command","configuration","identity","bound","max_grants","timeout_ms","nonce","constraints"});
            require(number(r.at("schema_version"),1,1)==1,"version_mismatch");response["request_id"]=number(r.at("request_id"),1,2147483647);
            auto command=r.at("command").get<std::string>();
            if(command=="quit") {response["status"]="ok";std::cout<<response.dump()<<std::endl;break;}
            if(command=="describe") {
                Configuration c(r.at("configuration"));struct utsname target{};require(!uname(&target),"uname_failed");
                response["metadata"]={{"identity",c.identity(self)},{"system",target.sysname},{"release",target.release},{"machine",target.machine},
                    {"platform","qnx"},{"control_transport","qnx-msgsend"},{"receive_handle_bytes",sizeof(rcvid_t)},{"mutex_owner_offset",offsetof(pthread_mutex_t,__owner)},
                    {"control_version",IM_VERSION},{"startup_policy",IM_STARTUP_POLICY},{"interception_scope",IM_SCOPE_POLICY}};
            } else if(command=="trial") {Trial trial(r,self);response["trial"]=trial.run();}
            else throw std::runtime_error("unsupported_command");
            response["status"]="ok";
        } catch(const std::exception& e) {response["reason"]=e.what();}
        std::cout<<response.dump(-1,' ',false,json::error_handler_t::replace)<<std::endl;
    }
}
