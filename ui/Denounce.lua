-- Copyright (c) 2026 Alan Wang
-- BNW has no button for denouncing another person. This one stays above the
-- trade screen while it is open and asks for a second click.
local them, trade, asked

local function refresh()
    local possible = them and Game.MatchSubmitDenounce(them)
    ContextPtr:SetHide(not possible)
    if not possible then return end
    local zh = Locale.GetCurrentLanguage().Type:upper() == "ZH_HANT_HK"
    local name = matchPlayerName(them, Game.MatchServerStatus())
    Controls.DenounceText:SetText(asked
        and (zh and "再按一次即公開譴責" .. name .. "，並終止友好關係與大使館" or "Click again to denounce " .. name .. " and end friendship and embassies")
        or (zh and "公開譴責" .. name or "Denounce " .. name))
end

LuaEvents.MatchTradeOpened.Add(function(player, screen)
    them, trade, asked = player, screen, false
    refresh()
end)

Controls.Denounce:RegisterCallback(Mouse.eLClick, function()
    if not asked then
        asked = true
        refresh()
        return
    end
    Game.MatchSubmitDenounce(them, true)
    them = nil
    ContextPtr:SetHide(true)
end)

ContextPtr:SetUpdate(function()
    if trade and trade:IsHidden() then
        them = nil
        ContextPtr:SetHide(true)
    end
end)
ContextPtr:SetHide(true)
