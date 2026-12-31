-- Copyright (c) 2026 Alan Wang
-- What the live tests ask a player's game to do. Every order goes through the
-- same functions as a click in Civ V's own screens. live_players.py puts the
-- chat scripts from ui/ in front of this file.
do
local answer = HostRequest
local alerts = {}
GameEvents.MatchOrderNotice.Add(function(reason) alerts[#alerts+1] = '"' .. reason .. '"' end)

local function me() return Players[Game.GetActivePlayer()] end

-- The order that waits for the server, as the DLL holds it
local function pending() return "[" .. table.concat({Game.MatchOrder(Game.GetActivePlayer())}, ",") .. "]" end

local function act(unit, wanted, value)
    HostSelect(unit:GetID())
    for index, info in pairs(GameInfoActions) do
        if info[wanted] == value then
            Game.HandleAction(index)
            return pending()
        end
    end
    error("No such action")
end

local function first(rows, allowed, wanted)
    local best
    for row in rows() do
        if allowed(row) and (row.Type == wanted or not best or best.Type ~= wanted and row.ID < best.ID) then best = row end
    end
    return best
end

local function openTile(unit)
    for radius = 1, 3 do
        for dx = -radius, radius do
            for dy = -radius, radius do
                local p = Map.PlotXYWithRangeCheck(unit:GetX(), unit:GetY(), dx, dy, radius)
                if p and p:GetNumUnits() == 0 and not p:IsCity() and not p:IsGoody(-1) and not p:IsWater()
                    and unit:CanMoveThrough(p) then
                    return p
                end
            end
        end
    end
end

local plans = { "BUILDING_MONUMENT", "BUILDING_GRANARY", "UNIT_WORKER", "BUILDING_LIBRARY", "BUILDING_MARKET" }

local function produce(city)
    local function push(kind, row)
        Game.CityPushOrder(city, OrderTypes["ORDER_" .. kind], row.ID, false, false, true)
        return "produce " .. row.Type
    end
    for _, name in ipairs(plans) do
        local building, unit = GameInfo.Buildings[name], GameInfo.Units[name]
        if building and city:CanConstruct(building.ID) then return push("CONSTRUCT", building) end
        if unit and Game.GetGameTurn() > 8 and city:CanTrain(unit.ID) then return push("TRAIN", unit) end
    end
    return push("TRAIN", assert(first(GameInfo.Units, function(row) return city:CanTrain(row.ID) end, "UNIT_WARRIOR")))
end

-- Give the next order that this turn needs, or end the turn. The caller waits for each decision.
local function nextOrder()
    local player = me()
    for unit in player:Units() do
        if unit:IsPromotionReady() and not unit:IsDelayedDeath() then
            local row = first(GameInfo.UnitPromotions, function(row) return unit:CanPromote(row.ID, -1) end)
            for index, info in pairs(GameInfoActions) do
                if info.SubType == ActionSubTypes.ACTIONSUBTYPE_PROMOTION and info.CommandData == row.ID then
                    HostSelect(unit:GetID())
                    Game.HandleAction(index)
                    return "promote " .. row.Type
                end
            end
        end
    end
    if not player:GetCapitalCity() then
        for unit in player:Units() do
            if unit:IsFound() then
                act(unit, "MissionType", GameInfoTypes.MISSION_FOUND)
                return "found"
            end
        end
    end
    for city in player:Cities() do
        if city:GetOrderQueueLength() == 0 and not city:IsPuppet() and not city:IsRazing() and not Game.MatchCapturePending(city) then
            return produce(city)
        end
    end
    if player:GetNumFreeTechs() > 0 or player:GetCurrentResearch() < 0 and not player:IsNoResearchAvailable() then
        local row = first(GameInfo.Technologies, function(row) return player:CanResearch(row.ID) end)
        assert(Game.MatchSubmitResearch(row.ID, player:GetNumFreeTechs(), -1, false))
        return "research " .. row.Type
    end
    if player:GetJONSCulture() >= player:GetNextPolicyCost() or player:GetNumFreePolicies() > 0 then
        local row = first(GameInfo.Policies, function(row) return player:CanAdoptPolicy(row.ID) end)
        if row then
            assert(Game.MatchSubmitPolicy(row.ID, true, true))
            return "policy " .. row.Type
        end
        row = first(GameInfo.PolicyBranchTypes, function(row) return player:CanUnlockPolicyBranch(row.ID) end, "POLICY_BRANCH_TRADITION")
        if row then
            assert(Game.MatchSubmitPolicy(row.ID, false, true))
            return "branch " .. row.Type
        end
    end
    if player:CanCreatePantheon(true) and Game.MatchPantheonPending(player:GetID()) then
        assert(Game.MatchSubmitPantheon(Game.GetAvailablePantheonBeliefs()[1], true))
        return "pantheon"
    end
    for unit in player:Units() do
        if unit:IsReadyToMove() and not unit:IsDelayedDeath() then
            if not unit:CanHold(unit:GetPlot()) then
                -- Two units share this tile, as after a new one left the city's production.
                HostSelect(unit:GetID())
                Game.SelectionListMove(assert(openTile(unit), "No open tile for " .. unit:GetID()), false, false)
                return "steps " .. unit:GetID()
            end
            act(unit, "MissionType", GameInfoTypes.MISSION_SKIP)
            return "skip " .. unit:GetID()
        end
    end
    Game.DoControl(GameInfoTypes.CONTROL_ENDTURN)
    return "end"
end

local function fighter(seat)
    local best
    for unit in Players[seat]:Units() do
        if unit:IsCombatUnit() and not unit:IsDead() and not unit:IsDelayedDeath() and (not best or unit:GetID() < best:GetID()) then best = unit end
    end
    return best
end

-- Spread out over land from one tile. Return the first step to each tile and its distance.
local function spread(from, open)
    local step, far, queue, at = {[from]=from}, {[from]=0}, {from}, 1
    while queue[at] do
        local id, plot = queue[at], Map.GetPlotByIndex(queue[at])
        at = at + 1
        for d = 0, 5 do
            local q = Map.PlotDirection(plot:GetX(), plot:GetY(), d)
            local to = q and q:GetPlotIndex()
            if q and not step[to] and not q:IsWater() and not q:IsMountain() and not q:IsCity() and open(q, to) then
                step[to], far[to] = id == from and to or step[id], far[id] + 1
                queue[#queue+1] = to
            end
        end
    end
    return step, far
end

-- The next tile for this player's warrior on the way to the other one, or how far apart they are
local function march(measure)
    local seat = Game.GetActivePlayer()
    local own, enemy = fighter(seat), fighter(1 - seat)
    if not own or not enemy then return measure and "-1" or "[]" end
    local war = Teams[own:GetTeam()]:IsAtWar(enemy:GetTeam())
    local start, goal = own:GetPlot():GetPlotIndex(), enemy:GetPlot():GetPlotIndex()
    local _, left = spread(goal, function() return true end)
    if measure then return tostring(left[start] or -1) end
    if own:GetMoves() <= 0 then return "[]" end
    -- Without a war, stop at the border.
    local step = spread(start, function(q, id)
        return (id == goal and war or q:GetNumUnits() == 0) and (q:GetOwner() < 0 or q:GetOwner() == seat or war)
    end)
    local best = start
    for id in pairs(step) do
        if left[id] and (not left[best] or left[id] < left[best]) then best = id end
    end
    if best == start then return "[]" end
    local tile = Map.GetPlotByIndex(step[best])
    return string.format("[%d,%d,%d]", own:GetID(), tile:GetX(), tile:GetY())
end

local play = {}
play.next = function()
    alerts = {}
    local order = nextOrder()
    assert(order == "end" or Game.MatchOrder(Game.GetActivePlayer()), order .. " sent nothing: " .. table.concat(alerts, " "))
    return string.format("%q", order)
end
play.idle = function()
    for unit in me():Units() do
        if unit:IsReadyToMove() and not unit:IsDelayedDeath() then return "true" end
    end
    return "false"
end
play.stuck = function()
    return string.format('{"blocker":%d,"alerts":[%s],"needs":%q}', me():GetEndTurnBlockingType(), table.concat(alerts, ","),
        tostring((Game.MatchPendingUnitChoice(me():GetID()))))
end
play["end"] = function()
    Game.DoControl(GameInfoTypes.CONTROL_ENDTURN)
    return "true"
end
play.ended = function() return tostring(Game.MatchTurnEnded()) end
play.move = function(id, x, y)
    HostSelect(tonumber(id))
    Game.SelectionListMove(assert(Map.GetPlot(tonumber(x), tonumber(y))), false, false)
    return pending()
end
play.march = function() return march(false) end
play.distance = function() return march(true) end
play.near = function()
    -- The warrior and an open tile beside it
    local unit = fighter(Game.GetActivePlayer())
    local tile = assert(openTile(unit))
    return string.format("[%d,%d,%d]", unit:GetID(), tile:GetX(), tile:GetY())
end
play.met = function() return tostring(Teams[me():GetTeam()]:IsHasMet(Players[1 - me():GetID()]:GetTeam())) end
play.war = function() return tostring(Game.MatchSubmitWar(Players[1 - me():GetID()]:GetTeam())) end
play.fighting = function() return tostring(Teams[me():GetTeam()]:IsAtWar(Players[1 - me():GetID()]:GetTeam())) end
play.say = function(hex)
    return tostring(matchSendChat((hex:gsub("%x%x", function(byte) return string.char(tonumber(byte, 16)) end))))
end
play.heard = function() return "[" .. table.concat(matchHeard, ",") .. "]" end
play.pings = function() return "[" .. table.concat(matchPings, ",") .. "]" end
play.alerts = function() return "[" .. table.concat(alerts, ",") .. "]" end
play.regents = function()
    local rows = {}
    for seat = 0, Game.MatchSeats() - 1 do rows[seat+1] = Game.MatchRegent(seat) end
    return "[" .. table.concat(rows, ",") .. "]"
end
play.timer = function()
    local paused, left, length = Game.MatchTurnClock()
    return string.format("[%s,%d,%d]", tostring(paused), left or -1, length or -1)
end
play.corrections = function()
    local _, observed, expected, after = Game.MatchCorrection(1)
    return observed and string.format("[%d,%d,%d]", observed, expected, after) or "[]"
end

function HostRequest(text)
    local words = {}
    for word in text:gmatch("%S+") do words[#words+1] = word end
    if words[1] ~= "play" then return answer(text) end
    return assert(play[words[2]], text)(unpack(words, 3))
end
end
