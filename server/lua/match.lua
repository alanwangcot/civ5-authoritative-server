-- Copyright (c) 2026 Alan Wang
-- The server's commands to its own game core. core.py puts state.lua in front of
-- this file, and the names of the orders in choice_fields.txt (fixedOrders).
-- A question starts with "match view" and changes nothing. An order names its
-- seat first. The journal keeps the text of each accepted order.
Game.SetOption("GAMEOPTION_QUICK_MOVEMENT", true)
Game.SetOption("GAMEOPTION_QUICK_COMBAT", true)
Game.SetOption("GAMEOPTION_SIMULTANEOUS_TURNS", true)
Game.SetOption("GAMEOPTION_POLICY_SAVING", true)

local productionOrders = {train=OrderTypes.ORDER_TRAIN, construct=OrderTypes.ORDER_CONSTRUCT,
    create=OrderTypes.ORDER_CREATE, maintain=OrderTypes.ORDER_MAINTAIN}
local productionModes = {[""]=0, [" replace"]=1, [" append"]=2, [" front"]=3,
    [" repeat"]=4, [" replacerepeat"]=5, [" appendrepeat"]=6, [" frontrepeat"]=7}
local function produce(text, apply)
    local seat, id, kind, item, suffix = text:match("produce ([0-7]) (%d+) (%a+) (%d+)(.*)$")
    local mode = productionModes[suffix]
    local order = productionOrders[kind]
    return mode ~= nil and order and Game.MatchProductionOrder(tonumber(seat), tonumber(id), order,
        tonumber(item), mode, apply)
end

local function foundCity(text, apply)
    local seat, id, x, y = text:match("found ([0-7]) (%d+) (%d+) (%d+)$")
    seat, id = tonumber(seat), tonumber(id)
    local p = Players[seat]
    local settler = p:GetUnitByID(id)
    if not p:IsHuman() or not p:IsTurnActive() or not settler or settler:GetID() ~= id or
        settler:GetOwner() ~= seat or settler:GetX() ~= tonumber(x) or settler:GetY() ~= tonumber(y) or
        -- Like Civ V, take a settler that sleeps or waits. The player's own game asks the same.
        -- Without movement left it founds the city on its next turn (TurnGate's queuedMove).
        settler:IsAutomated() or settler:IsBusy() or
        not settler:CanFound(settler:GetPlot()) then return false end
    if apply then
        local count = p:GetNumCities() + (settler:CanMove() and 1 or 0)
        HostMission(id, GameInfoTypes.MISSION_FOUND, -1, -1, seat)
        assert(p:GetNumCities() == count)
    end
    return true
end

-- The SDK also validates changing the current research topic.
local function research(text, apply)
    local seat, item, mode = text:match("research ([0-7]) (%d+) ?(%w*)$")
    if not seat or (mode ~= "" and mode ~= "append" and not tonumber(mode)) then return false end
    return Game.MatchResearchOrder(tonumber(seat), tonumber(item), apply, tonumber(mode) or 0, mode == "append")
end

-- The journal writes a name in hexadecimal, or "-" for an empty one.
local function typedName(hex)
    return (hex:gsub("-", ""):gsub("%x%x", function(byte) return string.char(tonumber(byte, 16)) end))
end

local function numbers(text)
    local fields = {}
    for n in text:gmatch("%-?%d+") do fields[#fields+1] = tonumber(n) end
    return fields
end

local function judge(fields)
    assert(#fields == 1 or #fields == 9 or #fields == 17)
    local sequence, accepted, targets, before = fields[1], {}, {}, HostSeed()
    -- Both receipts are checked before either step executes. A melee
    -- attacker takes retaliation damage before the second order is judged.
    local first
    if #fields == 17 and fields[5] == -22 and fields[3] >= 0 and fields[3] < Game.MatchSeats() then
        local actor = Players[fields[3]]:GetUnitByID(fields[4])
        if actor then first = {id=actor:GetID(), x=actor:GetX(), y=actor:GetY(), hp=actor:GetCurrHitPoints()} end
    end
    if #fields > 1 then Game.MatchBegin(sequence) end
    for i = 2, #fields, 8 do
        local applied, fromX, fromY, budget, victim, hp, shooter, repeats =
            Game.MatchAdjudicate(sequence, unpack(fields, i, i+7))
        -- The coordinator then goes back to the journal and refuses this order.
        assert(repeats ~= false, "The players' games would refuse this result")
        if applied then
            local owner, id, mission, x, y = unpack(fields, i+1, i+5)
            if #accepted == 1 and first and victim == first.id and x == first.x and y == first.y then
                hp = first.hp
            end
            targets[#targets+1] = {victim, hp, shooter}
            local endX, endY, left = fromX, fromY, 0
            if mission == -32 then
                assert(Players[owner]:GetCityByID(id):HasPerformedRangedStrikeThisTurn())
            else
                local unit = Players[owner]:GetUnitByID(id)
                -- A move into the fog can also end in a fight.
                if not unit or unit:IsDead() or (mission == -22 and unit:IsDelayedDeath()) then
                    endX, endY = -1, -1
                else
                    endX, endY, left = unit:GetX(), unit:GetY(), unit:GetMoves()
                end
            end
            accepted[#accepted+1] = "[" .. table.concat({owner, id, mission, x, y,
                endX, endY, left, fromX, fromY, budget}, ",") .. "]"
        end
    end
    -- In a pair the second shooter may already have taken damage. Only
    -- report its pre-hit HP as the first shot's target.
    for i, target in ipairs(targets) do
        if #accepted == 2 then target[3] = 0 end
        targets[i] = "[" .. table.concat(target, ",") .. "]"
    end
    return string.format('{"before":%.0f,"accepted":[%s],"targets":[%s]}', before, table.concat(accepted, ","), table.concat(targets, ","))
end

local function replaySteps(fields)
    assert(#fields == 0 or #fields == 11 or (#fields == 22 and fields[1] ~= fields[12] and
        (fields[4] ~= fields[15] or fields[5] ~= fields[16])))
    Game.MatchReplaySteps(Game.GetGameTurn(), unpack(fields))
    for i = 1, #fields, 11 do
        local owner, id, mission, _, _, x, y, remaining = unpack(fields, i, i+7)
        local unit = Players[owner]:GetUnitByID(id)
        if mission == -32 then
            local city = Players[owner]:GetCityByID(id)
            assert(city and city:GetX() == x and city:GetY() == y and city:HasPerformedRangedStrikeThisTurn())
        elseif x == -1 and y == -1 and remaining == 0 then
            assert(not unit or unit:IsDead() or unit:IsDelayedDeath())
        else
            assert(unit and unit:GetX() == x and unit:GetY() == y and unit:GetMoves() == remaining)
        end
    end
end

local resumed = {}  -- The last route each player continued

local function needsOrders(owner, force)
    for c in Players[owner]:Cities() do
        if Game.MatchCapturePending(c) or
            (Game.MatchProductionPending(c) and not c:IsPuppet() and not c:IsRazing()) then return true end
    end
    local last = resumed[owner]
    for unit in Players[owner]:Units() do
        if unit:IsPromotionReady() and not unit:IsDelayedDeath() and
            not Game.IsOption("GAMEOPTION_PROMOTION_SAVING") then return true end
        if Game.MatchAutoOrder(owner, unit:GetID()) then return true end
        -- AutoMission can leave the unit moving for a frame before the SDK
        -- reports its ordinary unit-orders blocker. Sleep, fortify and
        -- other waiting orders can leave unused moves on a settled unit.
        if not force and last and last.turn == Game.GetGameTurn() and last.id == unit:GetID() and
            not unit:IsDead() and unit:CanMove() and not unit:IsWaiting() and not unit:IsAutomated() then return true end
    end
    return false
end

local function routeAction(action, fields, apply)
    local first = action == "resume" and 2 or 1
    local owner, id = unpack(fields, first, first+1)
    if not owner or owner >= Game.MatchSeats() or not id then return false end
    local player = Players[owner]
    local unit = player:GetUnitByID(id)
    if not player:IsHuman() or not player:IsTurnActive() or HostReady(owner) or
        not unit or unit:GetID() ~= id or unit:GetOwner() ~= owner or unit:IsDead() or unit:IsBusy() then return false end

    if action == "resume" then
        -- A newly occupied goal is legal here. AutoMission decides whether
        -- to continue the route or wake the unit for a new order.
        local order = {Game.MatchAutoOrder(owner, id)}
        if #fields ~= 7 or fields[6] > Game.GetGameTurn() or fields[7] ~= 0 or
            table.concat(fields, " ") ~= table.concat(order, " ") then return false end
        if apply then
            HostAutoMission(owner, id)
            resumed[owner] = {turn=Game.GetGameTurn(), id=id}
        end
    elseif action == "skip" then
        if #fields == 4 and (unit:GetX() ~= fields[3] or unit:GetY() ~= fields[4]) then return false end
        if (#fields ~= 2 and #fields ~= 4) or not unit:CanMove() or not unit:CanHold(unit:GetPlot()) or
            -- A route or work under way can be cancelled, so it can be skipped too.
            not (unit:IsReadyToMove() or unit:CanDoCommand(CommandTypes.COMMAND_CANCEL, -1, -1)) then return false end
        if apply then
            HostMission(id, GameInfoTypes.MISSION_SKIP, -1, -1, owner)
            if resumed[owner] and resumed[owner].id == id then resumed[owner] = nil end
        end
    else
        return false
    end
    return true
end

-- One value per seat, in seat order.
local function eachSeat(value)
    local rows = {}
    for seat = 0, Game.MatchSeats()-1 do rows[seat+1] = tostring(value(Players[seat], seat)) end
    return "[" .. table.concat(rows, ",") .. "]"
end

local function viewRequest(text)
    if text == "match view alive" then return eachSeat(function(p) return p:IsAlive() end) end
    if text == "match view units busy" then
        for seat = 0, Game.MatchSeats()-1 do
            if Players[seat]:HasBusyUnit() then return "true" end
        end
        return tostring(Game.MatchAutomating())
    end
    if text == "match view limit" then
        local time = GameInfoTypes.VICTORY_TIME
        return string.format('{"turns":%d,"elapsed":%d,"minimum":%d,"time":%d,"scores":%s}',
            Game.GetMaxTurns(), Game.GetElapsedGameTurns(), GameDefines.MIN_GAME_TURNS_ELAPSED_TO_TEST_VICTORY + 1,
            Game.IsVictoryValid(time) and time or -1,
            eachSeat(function(p) return Game.GetTeamScore(p:GetTeam()) end))
    end
    if text == "match view clock" then
        -- The game's automatic length: the speed's base time, plus time for
        -- the most cities and the most units any one player has.
        local timers = {GAMESPEED_EPIC="TURNTIMER_SNAIL", GAMESPEED_STANDARD="TURNTIMER_MEDIUM", GAMESPEED_QUICK="TURNTIMER_FAST"}
        local timer = GameInfo.TurnTimers[timers[GameInfo.GameSpeeds[Game.GetGameSpeedType()].Type]]
        if not timer then return "0" end
        local cities, units = 0, 0
        for i = 0, GameDefines.MAX_CIV_PLAYERS - 1 do
            local p = Players[i]
            if p and p:IsAlive() then
                cities, units = math.max(cities, p:GetNumCities()), math.max(units, p:GetNumUnits())
            end
        end
        return tostring(timer.BaseTime + timer.CityResource * cities + timer.UnitResource * units)
    end
    local away = text:match("^match view routes ([0-7])$")
    if away then
        local rows, owner = {}, tonumber(away)
        for unit in Players[owner]:Units() do
            local order = {Game.MatchAutoOrder(owner, unit:GetID())}
            if #order == 7 and order[7] == 0 then
                rows[#rows+1] = "[" .. table.concat(order, ",") .. "]"
            end
        end
        return "[" .. table.concat(rows, ",") .. "]"
    end
    if text == "match view setup" then
        -- Every human may already be active while the city-states and
        -- barbarians are still spending their first turn's random draws.
        for i = Game.MatchSeats(), GameDefines.MAX_CIV_PLAYERS do
            local p = Players[i]
            if p and p:IsAlive() and p:IsTurnActive() then return "false" end
        end
        local rows = {}
        for seat = 0, Game.MatchSeats()-1 do
            local p = Players[seat]
            rows[#rows+1] = string.format('{"civ":"%s","human":%s,"active":%s,"simultaneous":%s,"difficulty":"%s","pottery":%d,"writing":%d}',
                GameInfo.Civilizations[p:GetCivilizationType()].Type, tostring(p:IsHuman()), tostring(p:IsTurnActive()), tostring(p:IsSimultaneousTurns()),
                GameInfo.HandicapInfos[p:GetHandicapType()].Type, p:GetResearchCost(GameInfoTypes.TECH_POTTERY),
                p:GetResearchCost(GameInfoTypes.TECH_WRITING))
        end
        return "[" .. table.concat(rows, ",") .. "]"
    end
    if text:match("^match view [0-7]$") then
        assert(tonumber(text:sub(-1)) == Game.GetActivePlayer())
        return view()
    end
    if text:match("^match view delegated [0-7]$") then return tostring(Game.MatchDelegated(tonumber(text:sub(-1)))) end
    if text == "match view regents" then return eachSeat(function(p) return Game.MatchRegent(p:GetID()) end) end
    local ending, force = text:match("^match view can end ([0-7]) ?(%a*)$")
    if ending then
        local owner = tonumber(ending)
        local p = Players[owner]
        force = force == "force"
        if Game.MatchDelegated(owner) then return "true" end
        for rival = 0, Game.MatchSeats()-1 do
            if rival ~= owner and p:GetNumTechsToSteal(rival) > 0 then return "false" end
        end
        local league = Game.GetActiveLeague()
        if league and (league:CanPropose(owner) or (league:IsInSession() and league:CanVote(owner))) then
            return "false"
        end
        -- Shift+Enter leaves idle units where they are, except one that has to move out of a shared tile.
        local idle = p:GetFirstReadyUnit()
        if idle and not (force and idle:CanHold(idle:GetPlot())) then return "false" end
        return tostring(p:IsHuman() and p:IsTurnActive() and not p:GetNextDigCompletePlot() and not p:HasBusyUnit()
            and not Game.MatchPendingUnitChoice(owner)
            -- Civ V asks for a topic only while the player makes science.
            and p:GetNumFreeTechs() == 0 and (p:GetCurrentResearch() >= 0 or p:IsNoResearchAvailable()
                                              or p:GetScienceTimes100() <= 0)
            and p:GetNumFreeGreatPeople() == 0 and p:GetNumMayaBoosts() == 0
            and not needsOrders(owner, force) and not Game.MatchPendingIdeology(owner)
            and not Game.MatchPantheonPending(owner) and not Game.MatchPendingReligion(owner))
    end
    if text:match("^match view research ") then return tostring(research(text, false)) end
    if text:match("^match view produce ") then return tostring(produce(text, false)) end
    if text:match("^match view found ") then return tostring(foundCity(text, false)) end
    error("Unknown question " .. text)
end

-- Every player's game rolls the loot, the strike or the reward from this same draw.
local rolls = {pillage = true, capture = true, goody = true, unitmission = true, coup = true}

-- Orders with fields of their own. Each returns false when the game core refuses it.
local orders = {}
function orders.found(text) return foundCity(text, true) end
function orders.produce(text) return produce(text, true) end
function orders.research(text) return research(text, true) end
function orders.resume(text) return routeAction("resume", numbers(text), true) end
function orders.skip(text) return routeAction("skip", numbers(text), true) end
function orders.capture(text)
    local seat, id, kind = text:match("^match capture ([0-7]) (%d+) (%a+)$")
    local action = ({annex=0, puppet=1, raze=2, liberate=3})[kind]
    return action and Game.MatchCaptureOrder(tonumber(seat), tonumber(id), action)
end
function orders.citizen(text)
    local seat, id, kind, item, fill = text:match("^match citizen ([0-7]) (%d+) (%a+) (%-?%d+) ?(%a*)$")
    local action = ({focus=0, avoid=1, work=2, unwork=3, reset=4, manual=5, assign=6, remove=7, sell=8, take=9, takefill=10})[kind]
    return action and (fill == "" or fill == "fill") and
        Game.MatchCitizenOrder(tonumber(seat), tonumber(id), action, tonumber(item), fill == "fill")
end
function orders.purchase(text)
    local seat, city, kind, item, cost = unpack(numbers(text))
    return Game.MatchPurchaseOrder(seat, city, kind, item, cost, text:match(" faith$") ~= nil)
end
function orders.plot(text)
    local seat, city, x, y, cost, stamp = unpack(numbers(text))
    return Game.MatchPlotOrder(seat, city, x, y, cost, stamp, text:match(" fill$") ~= nil)
end
function orders.queue(text) return Game.MatchQueueOrder(unpack(numbers(text))) end
function orders.spread(text)
    local seat, unit, origin, target = unpack(numbers(text))
    return Game.MatchFaithMissionOrder(seat, unit, 0, origin, target)
end
function orders.purge(text)
    local seat, unit, origin, target = unpack(numbers(text))
    return Game.MatchFaithMissionOrder(seat, unit, 1, origin, target)
end
function orders.spy(text)
    local seat, spy, target, city, diplomat = unpack(numbers(text))
    return Game.MatchEspionageOrder(seat, -56, spy, target, city, diplomat)
end
function orders.steal(text)
    local seat, tech, target, count = unpack(numbers(text))
    return Game.MatchEspionageOrder(seat, -57, tech, target, count)
end
function orders.proposal(text)
    local seat, league, repeal, item, choice = unpack(numbers(text))
    return Game.MatchLeagueOrder(seat, -51, league, repeal, item, choice)
end
function orders.ballot(text)
    local seat, abstain, first, a, second, b = unpack(numbers(text))
    return Game.MatchLeagueOrder(seat, -52-abstain, first, a, second, b)
end
function orders.prophet(text)
    local seat, unit, tile = unpack(numbers(text))
    return Game.MatchReligionOrder(seat, 0, unit, tile, 0, text:match(" enhance$") ~= nil)
end
function orders.religion(text)
    local seat, religion, tile, first, last = unpack(numbers(text))
    local name = typedName(text:match("^match religion %d %d+ %d+ %d+ %d+ %d+ (%x+)$") or "")
    return religion > 0 and Game.MatchReligionOrder(seat, religion, tile, first, last, false, name)
end
function orders.enhance(text)
    local seat, religion, tile, first, last = unpack(numbers(text))
    return religion > 0 and Game.MatchReligionOrder(seat, religion, tile, first, last, true, "")
end
function orders.pantheon(text)
    local seat, item = unpack(numbers(text))
    return Game.MatchPantheonOrder(seat, item, false)
end
function orders.reformation(text)
    local seat, item = unpack(numbers(text))
    return Game.MatchPantheonOrder(seat, item, true)
end
function orders.deal(text)
    local kind = text:match("^match deal [0-7] (%a+) [0-7] [%d ]+$")
    local action = ({offer=0, accept=1, decline=2, withdraw=3, counter=4})[kind]
    local fields = numbers(text)
    return action and Game.MatchDealOrder(fields[1], action, unpack(fields, 2))
end
function orders.greatperson(text)
    local seat, item, remaining = unpack(numbers(text))
    return Game.MatchGreatPersonOrder(seat, item, remaining, text:match(" maya$") ~= nil)
end
function orders.ideology(text)
    local seat, item = unpack(numbers(text))
    return Game.MatchPolicyOrder(seat, 2, item)
end
function orders.policy(text)
    local kind, seat, item, previous, tenets = text:match("^match policy [0-7] (%a+) "), unpack(numbers(text))
    if kind == "switch" then return Game.MatchPolicyOrder(seat, 3, item, previous, tenets) end
    return (kind == "branch" or kind == "policy") and Game.MatchPolicyOrder(seat, kind == "policy" and 1 or 0, item)
end
function orders.build(text)
    local seat, id, item, x, y = unpack(numbers(text))
    return Game.MatchBuildOrder(seat, id, item, x, y, false)
end
function orders.pillage(text)
    local seat, id, item, x, y = unpack(numbers(text))
    return Game.MatchBuildOrder(seat, id, item, x, y, true)
end
function orders.stance(text) return Game.MatchStanceOrder(unpack(numbers(text))) end
function orders.wake(text)
    local seat, id, x, y = unpack(numbers(text))
    return Game.MatchStanceOrder(seat, id, -15, x, y)
end
function orders.spaceship(text) return Game.MatchSpaceshipOrder(unpack(numbers(text), 1, 5)) end
function orders.rename(text)
    local seat, kind, id, name = text:match("^match rename (%d) (%a+) (%d+) ([%x-]+)$")
    kind = ({city=0, unit=1, congress=2})[kind]
    return kind and Game.MatchRenameOrder(tonumber(seat), kind, tonumber(id), typedName(name))
end

-- The server's own steps. These can't fail in a sound match.
function orders.steps(text)
    -- The recorded midpoint schedules the players' games.
    replaySteps(numbers(assert(text:match("^match steps %d+(.*)$"))))
    return true
end
function orders.regent(text) return Game.MatchRegentOrder(unpack(numbers(text))) end
function orders.reopen(text) return HostReopen(tonumber(text:sub(-1))) end
function orders.complete(text)
    -- The host counts living players only. A closed slot needs no command.
    HostComplete(tonumber(text:sub(-1)))
    return true
end
function orders.advance()
    -- The survivors had already ended when the last open player died.
    for seat = 0, Game.MatchSeats()-1 do
        assert(HostReady(seat) or not Players[seat]:IsAlive())
    end
    return HostTurnAllComplete()
end
function orders.state() return true end

function HostRequest(text)
    if text == "state" then return state(Players[Game.GetActivePlayer()]) end
    if text:match("^match view ") then return viewRequest(text) end
    if text:match("^match valid ") then
        return tostring(routeAction(text:match("^match valid (%a+) "), numbers(text), false))
    end
    if text:match("^match judge ") then return judge(numbers(text)) end
    local action = text:match("^match (%a+)")
    local telemetry = rolls[action] and string.format(',"before":%.0f', HostSeed()) or ""
    local done
    if fixedOrders[action] then
        done = Game["Match" .. fixedOrders[action] .. "Order"](unpack(numbers(text)))
    else
        done = (orders[action] or error("Unknown request " .. text))(text)
    end
    if not done then return "false" end
    -- Simultaneous turns activate every AI before processing them one at a time.
    -- Keep the real active bits and explicitly report an unfinished AI phase.
    local regency, ready = false, false
    for seat = 0, Game.MatchSeats()-1 do
        regency = regency or (Players[seat]:IsAlive() and not Players[seat]:IsHuman())
        ready = ready or Game.MatchDelegated(seat)
    end
    if regency then telemetry = telemetry .. ',"regencyReady":' .. tostring(ready) end
    if Game.MatchAutomating() then telemetry = telemetry .. ',"automating":true' end
    return string.format('{"turn":%d,"active":%s%s}', Game.GetGameTurn(),
        eachSeat(function(p) return p:IsTurnActive() end), telemetry .. gameResult())
end
