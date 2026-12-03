local Hall = {}
local function connect()
    bus.on("door.opened", function()
        local s = state.entities[entity_id]
        s.opened = (s.opened or 0) + 1
        entity.set_position(0, 3 * s.opened, -2)
    end)
end
function Hall:begin_play() connect() end
function Hall:on_restore() connect() end
function Hall:update()
    local s = state.entities[entity_id]
    s.steps = (s.steps or 0) + 1
    if s.steps == 1 then
        assert(game.state.transition("open"))
        assert(world.save("pending"))
    elseif s.steps == 4 then
        assert(s.opened == 1)
        assert(world.reference() == entity_id)
        assert(world.switch("Courtyard"))
    elseif s.steps == 5 then
        assert(game.state.get() == "open" and s.opened == 1)
        assert(world.save("returned"))
    elseif s.steps == 6 then
        assert(world.switch("courtyard"))
    end
end
return Hall
