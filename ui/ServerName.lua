-- Copyright (c) 2026 Alan Wang
-- The players' names. The save's own lobby names are blank, so the match
-- client passes them on by seat before each map.
local matchNames
local function matchPlayerName(player, seat)
    if player < 0 then return "" end  -- A notice from the server
    if not seat then return Players[player]:GetNickName() end
    if not matchNames then
        matchNames = {}
        for name in (Modding.OpenUserData("Civ5 Match", 1).GetValue("names") or ""):gmatch("[^\n]+") do
            -- Names are plain text. Civ's inline markup must not reach a label.
            matchNames[#matchNames+1] = name:gsub("%[", "［"):gsub("%]", "］")
        end
    end
    local zh = Locale.GetCurrentLanguage().Type:upper() == "ZH_HANT_HK"
    local name = matchNames[player+1] or (zh and "玩家 " or "Player ") .. (player + 1)
    if player == seat then name = name .. (zh and "（你）" or " (You)") end
    return name
end
