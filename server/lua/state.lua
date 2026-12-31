-- Copyright (c) 2026 Alan Wang
-- What one player's game contains, as far as that player may know it. The server
-- runs this for each seat, and the DLL runs the same text in the player's game.
local function state(player)
    local units = {}
    for unit in player:Units() do
        local extra = ""
        if unit:GetUnitClassType() == GameInfoTypes.UNITCLASS_WORKER
            or unit:GetUnitClassType() == GameInfoTypes.UNITCLASS_ARCHAEOLOGIST then
            local build = unit:GetBuildType()
            extra = string.format(',"build":%d,"progress":%d', build,
                build >= 0 and unit:GetPlot():GetBuildProgress(build) or 0)
        elseif unit:IsMustSetUpToRangedAttack() then
            extra = ',"setup":' .. tostring(unit:IsSetUpForRangedAttack())
        end
        local faith = unit:GetReligion()
        if faith > 0 then
            extra = extra .. string.format(',"religion":%d,"spreads":%d,"strength":%d',
                faith, unit:GetSpreadsLeft(), unit:GetConversionStrength())
        end
        if unit:GetDomainType() == DomainTypes.DOMAIN_AIR then
            extra = extra .. ',"intercept":' .. tostring(unit:GetActivityType() == ActivityTypes.ACTIVITY_INTERCEPT)
                .. ',"outOfInterceptions":' .. tostring(unit:isOutOfInterceptions())
        end
        if unit:IsEmbarked() then extra = extra .. ',"embarked":true' end
        if unit:IsAutomated() then extra = extra .. ',"automated":true' end
        if unit:IsDelayedDeath() or unit:IsInCombat() then extra = extra .. ',"busy":true' end
        units[#units+1] = string.format(
            '{"owner":%d,"id":%d,"type":"%s","x":%d,"y":%d,"moves":%d,"maxMoves":%d,"hp":%d,"maxHp":%d,"xp":%d%s}',
            unit:GetOwner(), unit:GetID(), GameInfo.Units[unit:GetUnitType()].Type,
            unit:GetX(), unit:GetY(), unit:GetMoves(), unit:MaxMoves(),
            unit:GetCurrHitPoints(), unit:GetMaxHitPoints(), unit:GetExperience(), extra)
    end
    local hostiles = {}
    local seat, team = player:GetID(), player:GetTeam()
    if seat < Game.MatchSeats() then
        for owner = 0, GameDefines.BARBARIAN_PLAYER do
            local enemy = Players[owner]
            if enemy and enemy:IsAlive() and Teams[team]:IsAtWar(enemy:GetTeam()) then
                for unit in enemy:Units() do
                    if not unit:IsDead() and not unit:IsDelayedDeath() and not unit:IsInCombat()
                        and unit:GetPlot():IsVisible(team, false)
                        and not unit:IsInvisible(team, false, 1) then
                        hostiles[#hostiles+1] = string.format('"%d-%d":["%s",%d,%d,%d,%d,%d]', owner, unit:GetID(),
                            GameInfo.Units[unit:GetUnitType()].Type, unit:GetX(), unit:GetY(), unit:GetCurrHitPoints(),
                            unit:GetPlot():HasBarbarianCamp() and 1 or 0, unit:GetMaxHitPoints())
                    end
                end
            end
        end
    end
    return string.format('{"net":%s,"turn":%d,"active":%s,"build":"%s","units":[%s],"gold":%d,"hostiles":{%s}}',
        tostring(Game.IsGameMultiPlayer()), Game.GetGameTurn(), tostring(player:IsTurnActive()),
        Game.MatchBuildID(),
        table.concat(units, ","), player:GetGold(), table.concat(hostiles, ","))
end

-- The engine selects a winning team and victory type. Losing a city
-- or becoming inactive by itself does not decide a match.
local function gameResult()
    local team, victory = Game.GetWinner(), Game.GetVictory()
    if team < 0 or victory < 0 then return "" end
    return string.format(',"result":{"team":%d,"victory":%d}', team, victory)
end

local function view()
    local seat = Game.GetActivePlayer()
    local p = Players[seat]
    local result = gameResult()
    if not p:IsAlive() and result == "" then result = ',"eliminated":true' end
    -- Report our listings and only the rival listings visible in the Exchange tab.
    local function offers(key, writing, art, artifact)
        if writing >= 0 or art >= 0 or artifact >= 0 then
            result = result .. string.format(',"%s":[%d,%d,%d]', key, writing, art, artifact)
        end
    end
    offers("workOffers", p:GetSwappableGreatWriting(), p:GetSwappableGreatArt(), p:GetSwappableGreatArtifact())
    -- Keys about one rival end in that seat, unless there is only one rival.
    local seats = Game.MatchSeats()
    local function about(key, rival) return seats > 2 and key .. "-" .. rival or key end
    for _, row in ipairs(p:GetOthersGreatWorks()) do
        if row.iPlayer < seats and row.iPlayer ~= seat then
            offers(about("rivalWorks", row.iPlayer), row.WritingIndex, row.ArtIndex, row.ArtifactIndex)
        end
    end
    -- Only the reporting player sees their agents and pending technology choice.
    local agents = {}
    for _, spy in ipairs(p:GetEspionageSpies()) do
        agents[#agents+1] = string.format('{"id":%d,"x":%d,"y":%d,"rank":"%s","state":"%s","turns":%d,"progress":%d,"diplomat":%s}',
            spy.AgentID, spy.CityX, spy.CityY, spy.Rank, spy.State, spy.TurnsLeft, spy.PercentComplete, tostring(spy.IsDiplomat))
    end
    if #agents > 0 then result = result .. ',"agents":[' .. table.concat(agents, ",") .. ']' end
    for rival = 0, seats-1 do
        local pendingTech = rival ~= seat and p:GetNumTechsToSteal(rival) or 0
        if pendingTech > 0 then result = result .. string.format(',"%s":%d', about("steals", rival), pendingTech) end
    end
    local picker, site = Game.MatchPendingUnitChoice(seat, ButtonPopupTypes.BUTTONPOPUP_CHOOSE_GOODY_HUT_REWARD)
    if picker then result = result .. string.format(',"goody":[%d,%d]', picker, site) end
    local rescued, original = Game.MatchPendingUnitChoice(seat, ButtonPopupTypes.BUTTONPOPUP_RETURN_CIVILIAN)
    if rescued then result = result .. string.format(',"civilian":[%d,%d]', rescued, original) end
    local dig = p:GetNextDigCompletePlot()
    if dig then result = result .. ',"archaeology":' .. dig:GetPlotIndex() end
    local pending, religion = Game.MatchPendingReligion(seat), p:GetReligionCreatedByPlayer()
    if pending then result = result .. (religion > 0 and ',"enhancing":' or ',"founding":') .. pending end
    if religion > 0 then
        local holy = Game.GetHolyCityForReligion(religion, seat)
        local name = Game.GetReligionName(religion)
        name = name ~= GameInfo.Religions[religion].Description and string.format(',"name":%q', name) or ""
        result = result .. string.format(',"religion":{"id":%d,"holy":%d,"beliefs":[%s]%s}', religion,
            holy and holy:Plot():GetPlotIndex() or -1, table.concat(Game.GetBeliefsInReligion(religion), ","), name)
    end
    if Game.MatchPantheonPending(seat) then result = result .. ',"pendingPantheon":true' end
    local faithEarned, threshold, prophets, freeEver, policies, added, bought = Game.MatchEarnings()
    local branches = {}
    for row in GameInfo.PolicyBranchTypes() do
        if p:IsPolicyBranchUnlocked(row.ID) then
            branches[#branches+1] = string.format("[%d,%s]", row.ID, tostring(p:IsPolicyBranchBlocked(row.ID)))
        end
    end
    result = result .. string.format(',"cultureEarned":%d,"previousCulture":%d,"policyCost":%d,"policies":[%s],"branches":[%s],"freePolicies":%d,"freePoliciesEver":%d,"freeTenets":%d,"era":%d',
        p:GetJONSCultureEverGenerated(), p:GetLastTurnLifetimeCulture(), p:GetNextPolicyCost(), table.concat(policies, ","),
        table.concat(branches, ","), p:GetNumFreePolicies(), freeEver, p:GetNumFreeTenets(), p:GetCurrentEra())
    result = result .. string.format(',"faithEarned":%d,"faithThreshold":%d,"prophets":%d,"faithPeople":%d,"faithPurchase":[%d,%d],"faithBought":[%s]',
        faithEarned, threshold, prophets, p:GetNumFaithGreatPeople(), p:GetFaithPurchaseType(), p:GetFaithPurchaseIndex(),
        table.concat(bought, ","))
    result = result .. string.format(',"whole":[%d,%d,%d,%d]', Game.MatchWhole())
    local admirals, promotions = Game.MatchTraining()
    local training = {}
    for unit in p:Units() do
        local owned = promotions[unit:GetID()]
        if owned then
            training[#training+1] = string.format('"%d":{"level":%d,"needed":%d,"ready":%s,"spent":%s,"promotions":[%s]}',
                unit:GetID(), unit:GetLevel(), unit:ExperienceNeeded(), tostring(unit:IsPromotionReady()),
                tostring(unit:IsOutOfAttacks()), table.concat(owned, ","))
        end
    end
    result = result .. string.format(',"combatXP":[%d,%d,%d,%d],"training":{%s}',
        p:GetCombatExperience(), p:GetNavalCombatExperience(), p:GetGreatGeneralsCreated(), admirals, table.concat(training, ","))
    if p:IsUsingMayaCalendar() then
        local chosen = {}
        for row in GameInfo.Units{Special = "SPECIALUNIT_PEOPLE"} do
            local cycle = p:GetUnitBaktun(row.ID)
            if cycle > 0 then chosen[#chosen+1] = string.format("[%d,%d]", row.ID, cycle) end
        end
        result = result .. string.format(',"maya":{"remaining":%d,"chosen":[%s],"repeatable":%s}',
            p:GetNumMayaBoosts(), table.concat(chosen, ","), tostring(p:IsFreeMayaGreatPersonChoice()))
    end
    local freePeople = p:GetNumFreeGreatPeople()
    if freePeople > 0 then result = result .. ',"freePeople":' .. freePeople end
    local ideology = p:GetLateGamePolicyTree()
    if ideology >= 0 then
        local tenets = {}
        for policy in GameInfo.Policies{PolicyBranchType = GameInfo.PolicyBranchTypes[ideology].Type} do
            if p:HasPolicy(policy.ID) then tenets[#tenets+1] = policy.ID end
        end
        result = result .. string.format(',"ideology":{"id":%d,"free":%d,"tenets":[%s]}',
            ideology, p:GetNumFreeTenets(), table.concat(tenets, ","))
        if p:GetPublicOpinionUnhappiness() > 0 then
            result = result .. string.format(',"pressure":[%d,%d]', p:GetPublicOpinionPreferredIdeology(), p:GetPublicOpinionUnhappiness())
        end
        if p:GetAnarchyNumTurns() > 0 then result = result .. ',"anarchy":' .. p:GetAnarchyNumTurns() end
    elseif Game.MatchPendingIdeology(seat) then
        result = result .. ',"pendingIdeology":true'
    end
    if p:GetGoldenAgeTurns() > 0 or p:GetNumUnitGoldenAges() > 0 then
        result = result .. string.format(',"goldenAge":{"turns":%d,"fromUnits":%d}',
            p:GetGoldenAgeTurns(), p:GetNumUnitGoldenAges())
    end
    for i = 0, seats-1 do
        assert(Players[i]:IsHuman() or not Players[i]:IsAlive() or Game.MatchDelegated(i))
    end
    local city, others = "null", {}
    local hasReligion = Game.GetNumReligionsFounded() > 0
    for c in p:Cities() do
        local tail = {}
        for index = 1, c:GetOrderQueueLength()-1 do
            local kind, item = c:GetOrderFromQueue(index)
            tail[index] = string.format("[%d,%d]", kind, item)
        end
        local orders = #tail > 0 and ',"tail":[' .. table.concat(tail, ",") .. ']' or ""
        local project = c:GetProductionProject()
        if project >= 0 then orders = orders .. ',"project":' .. project end
        local process = c:GetProductionProcess()
        if process >= 0 then orders = orders .. ',"process":' .. process end
        local workers, land = {}, {}
        for index = 1, c:GetNumCityPlots()-1 do
            local plot = c:GetCityIndexPlot(index)
            if plot and plot:GetOwner() == seat and plot:GetCityPurchaseID() == c:GetID() then
                land[#land+1] = index
            end
            if plot and c:IsWorkingPlot(plot) then
                workers[#workers+1] = string.format("[%d,%d]", index, c:IsForcedWorkingPlot(plot) and 1 or 0)
            end
        end
        local assignments = string.format(',"focus":%d,"avoid":%s,"workers":[%s],"land":[%s],"buildings":%d,"idle":%d',
            c:GetFocusType(), tostring(c:IsForcedAvoidGrowth()), table.concat(workers, ","), table.concat(land, ","),
            c:GetNumBuildings(), c:GetSpecialistCount(GameDefines.DEFAULT_SPECIALIST))
        if c:IsNoAutoAssignSpecialists() then
            local slots = {}
            for row in GameInfo.Buildings("SpecialistCount > 0") do
                if c:IsHasBuilding(row.ID) then
                    slots[#slots+1] = string.format("[%d,%d]", row.ID, c:GetNumSpecialistsInBuilding(row.ID))
                end
            end
            assignments = assignments .. ',"manualSlots":[' .. table.concat(slots, ",") .. ']'
        end
        if c:GetNumGreatWorks() > 0 then
            local works = {}
            for building in GameInfo.Buildings() do
                if building.GreatWorkCount > 0 and c:IsHasBuilding(building.ID) then
                    local class = GameInfoTypes[building.BuildingClass]
                    for slot = 0, building.GreatWorkCount - 1 do
                        local id = c:GetBuildingGreatWork(class, slot)
                        if id >= 0 then
                            works[#works+1] = string.format("[%d,%d,%d,%d]", class, slot, id, Game.GetGreatWorkType(id))
                        end
                    end
                end
            end
            assignments = assignments .. ',"works":[' .. table.concat(works, ",") .. ']'
        end
        if added[c:GetID()] then
            assignments = assignments .. ',"addedBuildings":[' .. table.concat(added[c:GetID()], ",") .. ']'
        end
        if hasReligion then
            local followers = {}
            for row in GameInfo.Religions() do
                local n = c:GetNumFollowers(row.ID)
                if n > 0 then followers[#followers+1] = string.format('"%d":%d', row.ID, n) end
            end
            assignments = assignments .. string.format(',"majority":%d,"followers":{%s}',
                c:GetReligiousMajority(), table.concat(followers, ","))
        end
        local conquest = string.format(',"x":%d,"y":%d,"hp":%d,"maxHp":%d,"capture":%s,"occupied":%s,"puppet":%s,"resistance":%d,"razing":%d,"bombarded":%s',
            c:GetX(), c:GetY(), c:GetMaxHitPoints()-c:GetDamage(), c:GetMaxHitPoints(), tostring(Game.MatchCapturePending(c)),
            tostring(c:IsOccupied()), tostring(c:IsPuppet()), c:GetResistanceTurns(), c:GetRazingTurns(),
            tostring(c:HasPerformedRangedStrikeThisTurn()))
        local value = string.format('{"id":%d,"owner":%d,"turn":%d,"population":%d,"food100":%d,"growth":%d,"queue":%d,"unit":%d,"building":%d,"needed":%d,"production100":%d%s}',
            c:GetID(), c:GetOwner(), Game.GetGameTurn(), c:GetPopulation(), c:GetFoodTimes100(), c:GrowthThreshold(), c:GetOrderQueueLength(),
            c:GetProductionUnit(), c:GetProductionBuilding(), c:GetProductionNeeded(), c:GetProductionTimes100(), orders .. assignments .. conquest)
        if c:IsCapital() then city = value else others[#others+1] = value end
    end
    local terrain = {}
    for id, jobs in pairs(Game.MatchWorkerPlots()) do
        local tile = Map.GetPlotByIndex(id)
        local resource = tile:GetResourceType(p:GetTeam())
        local progress = #jobs > 0 and "," .. table.concat(jobs, ",") or ""
        terrain[#terrain+1] = string.format('"%d":[%d,%d,%d,%d,%d,%d,%d%s]', id,
            tile:GetFeatureType(), tile:GetImprovementType(), tile:IsImprovementPillaged() and 1 or 0,
            tile:GetRouteType(), tile:IsRoutePillaged() and 1 or 0, resource,
            resource >= 0 and p:GetNumResourceTotal(resource, false) or 0, progress)
    end
    local opponent = ""
    local visible = {}
    local team = Teams[p:GetTeam()]
    -- City IDs are unique only within their owner's roster.
    for owner = 0, GameDefines.MAX_CIV_PLAYERS-1 do
        local enemy = Players[owner]
        if enemy and enemy:IsAlive() and owner ~= seat and (owner < seats or team:IsAtWar(enemy:GetTeam())) then
            for c in enemy:Cities() do
                if c:Plot():IsVisible(p:GetTeam(), false) then
                    visible[#visible+1] = string.format('"%d-%d":[%d,%d,%d,%d]', owner, c:GetID(), c:GetX(), c:GetY(),
                        c:GetMaxHitPoints()-c:GetDamage(), c:GetMaxHitPoints())
                end
            end
        end
    end
    if #visible > 0 then opponent = opponent .. ',"enemyCities":{' .. table.concat(visible, ",") .. '}' end
    local projects = {}
    for row in GameInfo.Projects() do
        local count = team:GetProjectCount(row.ID)
        if count > 0 then projects[#projects+1] = string.format('"%d":%d', row.ID, count) end
    end
    if #projects > 0 then result = result .. ',"projects":{' .. table.concat(projects, ",") .. '}' end
    local minors = Game.MatchGiftStatus()
    if #minors > 0 then opponent = opponent .. ',"cityStates":[' .. table.concat(minors, ",") .. ']' end
    -- What this player has open or signed with each of the others.
    local deals, relations, goods = Game.MatchDealStatus(seat)
    if deals ~= "[]" then opponent = opponent .. ',"deals":' .. deals end
    if relations ~= "[]" then opponent = opponent .. ',"relations":' .. relations end
    if goods ~= "[]" then opponent = opponent .. ',"goods":' .. goods end
    -- The comparison reports the public agenda and this player's own
    -- remaining decisions. Both game cores replay the ballots.
    local league = Game.GetActiveLeague()
    if league then
        local function resolutions(list)
            local rows = {}
            for _, item in ipairs(list) do
                rows[#rows+1] = string.format("[%d,%d,%d]", item.ID, item.Type, item.ProposerDecision or -1)
            end
            return "[" .. table.concat(rows, ",") .. "]"
        end
        opponent = opponent .. string.format(',"league":{"id":%d,"host":%d,"turns":%d,"session":%s,"proposals":%d,"votes":%d,"spent":%d,"enact":%s,"repeal":%s,"active":%s}',
            league:GetID(), league:GetHostMember(), league:GetTurnsUntilSession(), tostring(league:IsInSession()),
            league:GetRemainingProposalsForMember(seat), league:GetRemainingVotesForMember(seat),
            league:GetSpentVotesForMember(seat), resolutions(league:GetEnactProposals()),
            resolutions(league:GetRepealProposals()), resolutions(league:GetActiveResolutions()))
    end
    -- Only the current player's established outbound routes. Read the same
    -- per-turn yields in hundredths that the BNW trade overview displays.
    local routes = {}
    for _, r in ipairs(p:GetTradeRoutes()) do
        routes[#routes+1] = string.format("[%d,%d,%d,%d,%d,%d,%d,%d,%d]",
            r.FromCity:Plot():GetPlotIndex(), r.ToCity:Plot():GetPlotIndex(), r.ToID, r.Domain, r.TurnsLeft,
            r.FromGPT, r.FromScience, r.ToFood, r.ToProduction)
    end
    local tech = p:GetCurrentResearch()
    local cost, overflow = Game.MatchResearch100()
    local queue = {}
    if tech >= 0 then
        local science = Teams[p:GetTeam()]:GetTeamTechs()
        queue[1] = string.format("[%d,%d]", tech, science:GetResearchProgressTimes100(tech))
        if p:GetLengthResearchQueue() > 1 then
            for row in GameInfo.Technologies() do
                local pos = p:GetQueuePosition(row.ID)
                if pos > 1 then
                    queue[pos] = string.format("[%d,%d]", row.ID, science:GetResearchProgressTimes100(row.ID))
                end
            end
        end
    end
    return string.format('{"seat":%d,"seed":%.0f,"player":%s%s,"gold100":%d,"plotsBought":%d,"city":%s,"otherCities":[%s],"culture":%d,"faith":%d,"pantheon":%d,"tech":%d,"freeTechs":%d,"progress":%d,"cost100":%d,"overflow100":%d,"researchQueue":[%s],"routes":[%s],"terrain":{%s}}',
        seat, HostSeed(), state(p), opponent .. result, Game.MatchGold100(), p:GetNumPlotsBought(), city, table.concat(others, ","), p:GetJONSCulture(), p:GetFaith(), p:GetBeliefInPantheon(),
        tech, p:GetNumFreeTechs(), tech >= 0 and p:GetResearchProgress(tech) or 0, cost, overflow, table.concat(queue, ","),
        table.concat(routes, ","), table.concat(terrain, ","))
end
