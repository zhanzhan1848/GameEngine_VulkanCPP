local Player = {}

function Player:begin_play()
    local player = state.entities[entity_id]
    player.mana = 100
    player.castCost = 20
    bus.on("play.lightCreated", function(owner)
        if tonumber(owner) == entity_id then
            player.mana = player.mana - player.castCost
        end
    end)
end

return Player
