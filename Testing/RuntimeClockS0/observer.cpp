// Test-host adapters. Only the Player main translation unit calls these symbols.
// Every engine call is forwarded to the same dylib used by the ordinary Player.
#include "GameplayAPI.h"
#include "player_window.h"

#include <cerrno>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <string>
#include <thread>

extern "C" void PipelineTick(float);
extern "C" unsigned GetEntityPosition(unsigned, float*);
extern "C" unsigned PipelineRenderFrame(std::uint64_t, unsigned, unsigned);
extern "C" unsigned BlitRenderTargetToSurface(std::uint64_t, unsigned);

namespace {
using Clock = std::chrono::steady_clock;
constexpr auto missing = std::numeric_limits<unsigned long long>::max();

[[noreturn]] void fail(const char* message)
{
    std::fprintf(stderr, "[clock-s0] %s\n", message);
    std::exit(2);
}

unsigned read_option(const char* key)
{
    const char* text = std::getenv(key);
    if (!text || !*text) return 0;
    char* end{};
    errno = 0;
    long value = std::strtol(text, &end, 10);
    if (*end || errno || value < 0 || value > 1000000) fail(key);
    return static_cast<unsigned>(value);
}

FILE* output(const char* name, const char* header)
{
    const char* dir = std::getenv("PRIMAL_S0_OUT");
    if (!dir || *dir != '/') fail("Set PRIMAL_S0_OUT to an existing absolute output directory.");
    const auto path = std::string(dir) + "/" + name;
    FILE* file = std::fopen(path.c_str(), "wx");
    if (!file) fail(path.c_str());
    std::setvbuf(file, nullptr, _IOLBF, 0);
    std::fprintf(file, "%s\n", header);
    return file;
}

long long nanos(Clock::time_point time)
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(time.time_since_epoch()).count();
}

struct Subject {
    const char* name;
    const char* task;
    unsigned long long id{missing};
};

struct Observation {
    FILE* steps = output("steps.csv", "host_step,gameplay_frame,dt_s,tick_start_ns,tick_end_ns,entity,state,task_id,task_state,x,y,z,player_x,player_y,player_z");
    FILE* events = output("events.csv", "host_step,trace_index,trace_frame,kind,detail");
    FILE* presents = output("presents.csv", "host_step,render_ok,blit_ok,render_return_ns,blit_return_ns,player_x,player_y,player_z");
    Subject subjects[2]{{"Door", "open_door"}, {"Guard", "patrol_quality"}};
    unsigned long long player{missing};
    unsigned host_step{}, trace_cursor{}, blit_count{}, render_result{};
    Clock::time_point render_return{}, last_release{};
    unsigned cap_hz = read_option("PRIMAL_S0_CAP_HZ");
    unsigned stop_after = read_option("PRIMAL_S0_STOP_AFTER_BLITS");
};

Observation& log()
{
    static Observation obs;
    return obs;
}

void position(unsigned long long entity, float (&out)[3])
{
    if (entity > UINT32_MAX || !GetEntityPosition(static_cast<unsigned>(entity), out))
        fail("Cannot read position from the registered entity.");
}
} // namespace

extern "C" unsigned S0RegisterNamedEntity(unsigned long long entity, const char* name)
{
    const auto result = GameplayRegisterNamedEntity(entity, name);
    if (result != 0 || !name) return result;
    auto& obs = log();
    if (std::strcmp(name, "Player") == 0) obs.player = entity;
    for (auto& subject : obs.subjects) {
        if (std::strcmp(name, subject.name) == 0) subject.id = entity;
    }
    return result;
}

extern "C" void S0PipelineTick(float dt)
{
    auto& obs = log();
    const auto start = Clock::now();
    PipelineTick(dt);
    const auto end = Clock::now();
    ++obs.host_step;
    const auto frame = GameplayFrameCount();
    float player[3]{};
    position(obs.player, player);
    for (const auto& subject : obs.subjects) {
        if (subject.id == missing) continue;
        char state[64]{};
        unsigned task{};
        if (GameplayGetState(subject.id, state, sizeof(state)) ||
            GameplayTaskGetState(subject.id, subject.task, &task))
            fail("Cannot read fixture machine/task state.");
        float pos[3]{};
        position(subject.id, pos);
        std::fprintf(obs.steps, "%u,%u,%.9g,%lld,%lld,%s,%s,%s,%u,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g\n",
            obs.host_step, frame, dt, nanos(start), nanos(end), subject.name, state, subject.task,
            task, pos[0], pos[1], pos[2], player[0], player[1], player[2]);
    }
    const auto count = GameplayTraceRecordCount();
    for (; obs.trace_cursor < count; ++obs.trace_cursor) {
        gameplay_trace_record_pod event{};
        if (GameplayTraceGetRecord(obs.trace_cursor, &event)) fail("Cannot read fixture trace.");
        // These fixture details use "|" for fields and contain no CSV separators.
        if (std::strpbrk(event.detail, ",\"\r\n")) fail("Unexpected CSV delimiter in fixture detail.");
        std::fprintf(obs.events, "%u,%u,%u,%u,%s\n",
            obs.host_step, obs.trace_cursor, event.frame, event.kind, event.detail);
    }
}

extern "C" unsigned S0RenderFrame(std::uint64_t target, unsigned camera, unsigned surface)
{
    auto& obs = log();
    obs.render_result = PipelineRenderFrame(target, camera, surface);
    obs.render_return = Clock::now();
    return obs.render_result;
}

extern "C" unsigned S0Blit(std::uint64_t target, unsigned surface)
{
    auto& obs = log();
    const auto result = BlitRenderTargetToSurface(target, surface);
    const auto end = Clock::now();
    ++obs.blit_count;
    float player[3]{};
    position(obs.player, player);
    std::fprintf(obs.presents, "%u,%u,%u,%lld,%lld,%.9g,%.9g,%.9g\n",
        obs.host_step, obs.render_result, result, nanos(obs.render_return), nanos(end),
        player[0], player[1], player[2]);
    // Optional host pacing follows the real blit. The timestamps above describe
    // CPU call returns. They do not measure GPU completion or display scanout.
    if (obs.cap_hz) {
        if (obs.last_release != Clock::time_point{})
            std::this_thread::sleep_until(obs.last_release + std::chrono::nanoseconds(1000000000 / obs.cap_hz));
        obs.last_release = Clock::now();
    }
    return result;
}

extern "C" int S0WindowPump()
{
    const int live = PlayerWindowPump();
    auto& obs = log();
    if (obs.stop_after && obs.blit_count >= obs.stop_after) return 0;
    return live;
}
