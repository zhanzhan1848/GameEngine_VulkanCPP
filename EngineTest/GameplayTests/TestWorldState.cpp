// Runs through the same EngineDLL ABI as a packaged Player. The saved entity is
// rebuilt at a different native handle and the old world and Lua VM are gone.
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

extern "C" {
uint32_t CreateEntity(float, float, float);
void DestroyEntity(uint32_t);
uint32_t GetEntityPosition(uint32_t, float*);
uint32_t ScriptEnsureSystems();
uint64_t ScriptCreateForEntity(uint32_t, const char*, const char**, const char**, uint32_t);
void ScriptDestroyForEntity(uint64_t);
void ScriptEndPlaySession();
void PipelineTick(float);
void GameplayClear();
uint32_t NavigationBake(const float*,uint32_t,const uint32_t*,uint32_t,const float*);
uint32_t NavigationMoveTo(uint64_t,const float*,float);
void NavigationClear();
uint32_t GameplayRegisterNamedEntity(unsigned long long, const char*);
uint32_t GameplayTriggerAdd(unsigned long long, const void*, const char*, uint32_t);
uint32_t GameplayTaskBegin(unsigned long long, const char*);
uint32_t GameplayTaskAddCondition(uint32_t, const void*);
uint32_t GameplayTaskEnd();
uint32_t GameplayTaskGetState(unsigned long long, const char*, uint32_t*);
int WorldCaptureState(const uint32_t*, const char* const*, uint32_t, void*, uint32_t);
int WorldValidateState(const char* const*, uint32_t, const void*, uint32_t);
int WorldRestoreState(const uint32_t*, const char* const*, uint32_t, const void*, uint32_t);
void WorldSetRestoringScripts(int);
void WorldDiscardPendingState();
const char* WorldStateLastError();
}

namespace {
constexpr float dt = 1.f / 60;
const char* stable = "character-guid";
struct Predicate {
    uint8_t kind{}, op{};
    uint16_t reserved{};
    char a[32]{}, b[32]{}, key[64]{};
    float value{}, spare{};
};
static_assert(sizeof(Predicate) == 140);

void require(bool ok, const char* message) {
    if (!ok) {
        std::fprintf(stderr, "TestWorldState failed: %s (%s)\n", message, WorldStateLastError());
        std::exit(1);
    }
}
struct Actor {
    uint32_t handle;
    uint64_t script;
    void stop() const {
        ScriptDestroyForEntity(script);
        GameplayClear();
        WorldDiscardPendingState();
        ScriptEndPlaySession();
        DestroyEntity(handle);
    }
    std::vector<uint8_t> capture() const {
        const int length = WorldCaptureState(&handle, &stable, 1, nullptr, 0);
        require(length > 0, "query size");
        std::vector<uint8_t> bytes(length);
        require(WorldCaptureState(&handle, &stable, 1, bytes.data(), length) == length, "write slot");
        return bytes;
    }
    bool restore(const std::vector<uint8_t>& bytes) const {
        return WorldRestoreState(&handle, &stable, 1, bytes.data(), uint32_t(bytes.size())) == 1;
    }
    unsigned task() const {
        unsigned result{};
        require(GameplayTaskGetState(handle, "edge", &result) == 0, "task query");
        return result;
    }
};

Actor create(const std::filesystem::path& script, bool restoring) {
    require(ScriptEnsureSystems() == 1, "init script system");
    auto id = CreateEntity(0,0,0);
    require(GameplayRegisterNamedEntity(id, "EightNNN") == 0, "register 8-byte name");
    WorldSetRestoringScripts(restoring);
    auto handle = ScriptCreateForEntity(id, script.string().c_str(), nullptr, nullptr, 0);
    WorldSetRestoringScripts(0);
    require(handle != UINT64_MAX && handle != UINT32_MAX, "attach script");

    Predicate pred;
    pred.kind = 2; pred.op = 3; pred.value = dt; // timer >= 1 step
    require(GameplayTriggerAdd(id, &pred, "nativeEdge", 0) == 0, "install one-shot trigger");
    pred.kind = 3; pred.value = 1; std::strcpy(pred.key, "nativeEdge");
    require(GameplayTaskBegin(id, "edge") == 0 && GameplayTaskAddCondition(0,&pred) == 0 &&
            GameplayTaskEnd() == 0, "install counted event task");
    return {id,handle};
}

void check_navigation() {
    const float floor[] = {-10,0,-10, -10,0,10, 10,0,10, 10,0,-10};
    const uint32_t indices[] = {0,1,2,0,2,3};
    const float target[] = {4,0,2};
    auto bake = [&] { require(NavigationBake(floor,4,indices,6,nullptr)==0, "bake grid"); };
    bake();
    Actor first{CreateEntity(0,0,0),0};
    require(NavigationMoveTo(first.handle,target,2)==0, "start path");
    for (int i=0; i<15; ++i) PipelineTick(dt);
    float saved[3]{}, expected[3]{}, actual[3]{};
    GetEntityPosition(first.handle,saved);
    const auto snapshot=first.capture();
    for (int i=0; i<20; ++i) PipelineTick(dt);
    GetEntityPosition(first.handle,expected);
    require(saved[0] != expected[0], "navigation moved after checkpoint");
    NavigationClear();
    DestroyEntity(first.handle);
    bake();
    Actor resumed{CreateEntity(saved[0],saved[1],saved[2]),0};
    require(resumed.restore(snapshot), "restore navigation path on equivalent bake");
    for (int i=0; i<20; ++i) PipelineTick(dt);
    GetEntityPosition(resumed.handle,actual);
    require(!std::memcmp(expected,actual,sizeof(actual)), "navigation continuation matches baseline");
    NavigationClear();
    DestroyEntity(resumed.handle);
}

void position(const Actor& a, int x, int y, int z) {
    float p[3]{};
    require(GetEntityPosition(a.handle,p) == 1, "read entity position");
    if (p[0] != x || p[1] != y || p[2] != z) {
        std::fprintf(stderr,"expected (%d,%d,%d), got (%g,%g,%g)\n", x,y,z,p[0],p[1],p[2]);
        require(false, "held state / event count / logical step");
    }
}
}

int main() {
    const auto nonce = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto file = std::filesystem::temp_directory_path() /
                      ("primal-world-state-" + std::to_string(nonce) + ".lua");
    {
        std::ofstream out(file);
        out << R"LUA(
local M = {}
local function wire()
    bus.on("test.data", function(value)
        if value[3].ready and value.name == "a\0b" then
            state.entities[entity_id].tables = (state.entities[entity_id].tables or 0) + 1
        end
    end)
    bus.on("test.integer", function(value)
        if math.type(value) == "integer" and value == 9007199254740993 then
            state.entities[entity_id].integers = (state.entities[entity_id].integers or 0) + 1
        end
    end)
    bus.on("nativeEdge", function(bytes)
        if bytes == "entity=EightNNN\0" then
            state.entities[entity_id].edges = (state.entities[entity_id].edges or 0) + 1
        end
    end)
end
function M:begin_play()
    state.entities[entity_id].legacy = 41
    wire()
    bus.emit("test.data", {[3]={ready=true}, name="a\0b"})
    bus.emit("test.integer", 9007199254740993)
end
function M:on_restore()
    local s = state.entities[entity_id]
    if s.legacy ~= nil then
        s.score = s.legacy
        s.legacy = nil
    end
    wire()
end
function M:update()
    local s = state.entities[entity_id]
    entity.set_position((s.score or s.legacy or 0) + (s.tables or 0) + (s.integers or 0),
                        s.edges or 0, state.engine.frame)
end
return M
)LUA";
        require(bool(out), "write Lua fixture");
    }
    auto a = create(file, false);
    const auto initial = a.capture(); // two pending Lua events, not yet consumed
    const auto old_handle = a.handle;
    a.stop();
    require(WorldValidateState(&stable,1,initial.data(),uint32_t(initial.size()))==1,
            "validate inactive scene without a resident VM");
    const char* wrong="another-stable-id";
    require(!WorldValidateState(&wrong,1,initial.data(),uint32_t(initial.size())),
            "reject unknown suspended scene identity");
    auto bad_event=initial;
    const std::string integer="i9007199254740993";
    auto tag=std::search(bad_event.begin(),bad_event.end(),integer.begin(),integer.end());
    require(tag!=bad_event.end(),"find encoded Lua integer");
    *tag='z';
    require(!WorldValidateState(&stable,1,bad_event.data(),uint32_t(bad_event.size())),
            "reject malformed pending Lua event without a resident VM");
    auto b = create(file, true);
    require(old_handle != b.handle, "native handle changed");
    require(b.restore(initial), "restore initial pending Lua events and migrate field");
    PipelineTick(dt);
    position(b,41,0,1);
    require(b.task() == 0, "native trigger emitted but still pending");
    const auto edge = b.capture(); // native payload has exactly sizeof(LuaEventPayload) bytes on LP64
    PipelineTick(dt);
    position(b,43,0,2);
    require(b.task() == 1, "native event counted");
    PipelineTick(dt);
    position(b,43,1,3);
    auto before_bad = b.capture();
    auto broken = edge;
    broken.pop_back();
    require(!b.restore(broken), "reject truncated candidate");
    require(b.capture() == before_bad, "failed restore leaves old state intact");
    b.stop();

    auto c = create(file,true);
    require(c.restore(edge), "restore pending native event, clock and trigger edge");
    PipelineTick(dt);
    position(c,43,0,2);
    require(c.task() == 1, "task terminal after restored event");
    PipelineTick(dt);
    position(c,43,1,3);
    PipelineTick(dt);
    position(c,43,1,4);
    c.stop();
    {
        std::ofstream out(file);
        out << "return { begin_play=function() bus.emit('cannot.save',{fn=function() end}) end }";
    }
    auto bad = create(file,false);
    require(WorldCaptureState(&bad.handle,&stable,1,nullptr,0) < 0 &&
            std::string(WorldStateLastError()).find("cannot.save") != std::string::npos,
            "unsupported Lua closure names pending event in error");
    bad.stop();
    {
        std::ofstream out(file);
        out << "return { on_restore=function() error('schema migration failed') end }";
    }
    auto migration=create(file,true);
    require(!migration.restore(initial) && std::string(WorldStateLastError()).find("schema migration failed")!=std::string::npos,
            "migration failure identifies failed hook");
    migration.stop();
    {
        std::ofstream out(file);
        out << R"LUA(return {
          begin_play=function()
            local function once() state.game.posted=(state.game.posted or 0)+1 end
            post(once)
            post_delayed(0,once)
            post_delayed_wall(0,once)
          end,
          update=function() entity.set_position(state.game.posted or 0,0,0) end
        })LUA";
    }
    auto legacy=create(file,false);
    require(WorldCaptureState(&legacy.handle,&stable,1,nullptr,0)<0,
            "pending legacy callbacks block unsafe capture");
    PipelineTick(dt);
    PipelineTick(dt);
    position(legacy,3,0,0);
    auto settled=legacy.capture();
    legacy.stop();
    auto reconnected=create(file,true);
    require(reconnected.restore(settled),"restore legacy script after callback completion");
    PipelineTick(dt);
    position(reconnected,3,0,0);
    reconnected.stop();
    check_navigation();
    std::filesystem::remove(file);
    std::puts("TestWorldState passed");
}
