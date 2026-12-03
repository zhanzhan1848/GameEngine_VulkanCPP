local Guard = {}
function Guard:update()
    local s = state.entities[entity_id]
    s.ticks = (s.ticks or 0) + 1
    entity.set_position(2, 0, s.ticks)
end
return Guard
