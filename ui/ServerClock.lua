-- Copyright (c) 2026 Alan Wang
-- The stock timer shows the server's clock. The engine's own timer stays off,
-- because it would end a turn on one PC before the server agreed.
local matchLength, matchShown = 0, nil
local matchNativeLength, matchNativeShow = getEndTurnTimerLength, showEndTurnTimer
function getEndTurnTimerLength()
    return matchLength > 0 and matchLength or matchNativeLength()
end
function showEndTurnTimer()
    return matchShown or matchNativeShow()
end

local matchWait = 0
ContextPtr:SetUpdate(function(elapsed)
    matchWait = matchWait - elapsed
    if matchWait > 0 then return end
    matchWait = 0.2
    local paused, left, length = Game.MatchTurnClock()
    if paused == nil then return end
    local shown = paused or length ~= nil
    if shown ~= matchShown then
        matchShown = shown
        Controls.TurnTimeRoot:SetHide(not shown)
    end
    if not shown then return end
    matchLength = (length or 0) / 1000
    OnEndTurnTimerUpdate(length and 1 - left / length or 0)
    if paused then
        local zh = Locale.GetCurrentLanguage().Type:upper() == "ZH_HANT_HK"
        Controls.TimerCountDown:SetText(zh and "已暫停" or "Paused")
    end
end)
