local Courtyard = {}
function Courtyard:update()
    local s = state.entities[entity_id]
    s.t = (s.t or 0) + 1
    if s.t == 1 then
        assert(world.reference() == nil)
        s.first = assert(world.spawn("Guard", 1, 0, 0))
        s.second = assert(world.spawn("Guard", 2, 0, 0))
    elseif s.t == 3 then
        assert(world.resolve("courtyard", s.first .. "/guard-body"))
        assert(world.destroy(s.first))
    elseif s.t == 4 then
        assert(not world.resolve("courtyard", s.first .. "/guard-body"))
        assert(world.resolve("courtyard", s.second .. "/guard-body"))
        assert(world.save("patrol"))
    elseif s.t == 7 then
        assert(world.switch("hall"))
    elseif s.t == 9 then
        assert(world.resolve("courtyard", s.second .. "/guard-body"))
        assert(world.save("final"))
    end
end
return Courtyard
