-- Copyright (c) 2026 Alan Wang
-- The two repairs which go through Lua. The server names what the player's game
-- reported and what it should be. Anything else that changed meanwhile stops it.
local function repairMoves(turn, owner, id, x, y, observed, expected)
    if turn ~= Game.GetGameTurn() or owner ~= Game.GetActivePlayer() then return false end
    local player = Players[owner]
    local unit = player:GetUnitByID(id)
    if not player:IsTurnActive() or not unit or unit:GetOwner() ~= owner or unit:GetID() ~= id
        or unit:GetX() ~= x or unit:GetY() ~= y or unit:GetMoves() ~= observed
        or unit:IsDead() or unit:IsDelayedDeath() or unit:IsInCombat() or observed == expected
        -- A unit can have more than its maximum left, as when a golden age has just ended.
        or observed > math.max(unit:MaxMoves(), expected) then return false end
    -- A terrain charge can leave negative moves. Both values must still be exhausted.
    if math.min(observed, expected) < 0 and math.max(observed, expected) > 0 then return false end
    unit:SetMoves(expected)
    return unit:GetMoves() == expected
end

local function repairHealth(turn, owner, id, x, y, observed, expected, opponent, apply)
    if not Players[owner] then return false end
    local unit = Players[owner]:GetUnitByID(id)
    if not unit or unit:GetID() ~= id then return false end
    local max = unit:GetMaxHitPoints()
    return apply(turn, owner, id, unit:GetUnitType(), x, y, max - observed, max - expected, opponent) or false
end
