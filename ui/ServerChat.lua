-- Copyright (c) 2026 Alan Wang
-- Reuse BNW's chat display. Only the server's echo adds a local entry.
local function matchChatFailed()
    Events.GameplayAlertMessage(Locale.GetCurrentLanguage().Type:upper() == "ZH_HANT_HK"
        and "訊息未送出。請確認你仍與伺服器連線。" or "Message not sent. Check your connection to the server.")
end

local function matchSendChat(text)
    local sent = Game.MatchSendChat(text, g_iChatPlayer)
    if sent == nil then
        Network.SendChat(text, g_iChatTeam, g_iChatPlayer)
    elseif not sent then
        matchChatFailed()
        return false
    end
    return true
end

GameEvents.MatchChat.Add(function(sender, text, to)
    if sender == -1 then
        matchChatFailed()
    elseif sender == -2 then
        if text:match("^ping|") then
            LuaEvents.MatchPings(text)
            return
        end
        if text == "passed|remake" then LuaEvents.MatchRemake() end
        local words, alert = matchNotice(text)
        if not words then return end
        if alert then Events.GameplayAlertMessage(words) end
        -- Keep it in the chat log too, for a player who missed the alert.
        OnChat(-2, -1, words, -1)
    else
        -- A player's words are plain text, including Civ's inline markup.
        text = text:gsub("%[", "［"):gsub("%]", "］")
        OnChat(sender, to, text, to >= 0 and ChatTargetTypes.CHATTARGET_PLAYER or -1)
    end
end)
