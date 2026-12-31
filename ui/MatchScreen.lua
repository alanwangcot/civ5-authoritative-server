-- Copyright (c) 2026 Alan Wang
-- Joins the match from the main menu, moves a running game to a new map and
-- shows votes. The match client (client/MatchPlay.cs) says what to do through
-- Civ V's own user data file. One text value holds a whole update, so a read
-- never mixes two of them. The main menu and a running game each load a copy of
-- this script. install.py puts "local inGame" in front of it.
local data = Modding.OpenUserData("Civ5 Match", 1)
local zh = Locale.GetCurrentLanguage().Type:upper() == "ZH_HANT_HK"
local PERIOD, STALE = .5, 6  -- Seconds
local elapsed, silent = PERIOD, 0
local last, shown, answered, pressed, leaving, remaking

-- What the client reports, in English and Chinese. {1} is the server's address.
local messages = {
    connecting = { "Connecting to the match…", "正在連接對局…" },
    loading = { "Entering the match…", "正在進入對局…" },
    remake = { "Remake: the server is creating the new map…", "重開：伺服器正在產生新地圖…" },
    unreachable = { "Can't reach {1} yet. Trying again…", "暫時無法連接 {1}，正在重試…" },
    occupied = { "This seat is still connected. Close its other game, or wait up to three minutes.",
                 "席位仍在連線中。請關閉其他遊戲，或等待最多三分鐘。" },
    left = { "You left the match.", "你已離開對局。" },
    failed = { "The game could not load this match.", "遊戲無法載入這場對局。" },
    stuck = { "Your game could not go on several times, so the match is no longer loaded by itself. You can return to it from the main menu.",
              "你的遊戲多次無法繼續對局，已停止自動載入。你可以從主選單回到對局。" },
}
-- After these the player decides when to go on.
local waits = { left = true, failed = true, stuck = true }

local function hide()
    Controls.Panel:SetHide(true)
    Controls.Notice:SetHide(true)
    Controls.Veil:SetHide(true)
end

local function load(id, path)
    -- Each request loads once. The new game reads the same request again.
    if data.GetValue("loading") == id then return end
    local header = PreGame.GetFileHeader(path)
    if not header or header.GameType ~= GameTypes.GAME_SINGLE_PLAYER or Modding.CanLoadSavedGame(path) > 0 then
        data.SetValue("failed", id)
        return
    end
    data.SetValue("loading", id)
    leaving = id
    -- After a remake the finished map stays covered until the loading screen opens.
    if not remaking then hide() end
    if not inGame then
        PreGame.SetInternetGame(false)
        PreGame.SetGameType(GameTypes.GAME_SINGLE_PLAYER)
    end
    UIManager:SetUICursor(1)
    Events.PlayerChoseToLoadGame(path)
end

local function show(code, detail)
    local words = messages[code]
    if not words then return hide() end
    words = words[zh and 2 or 1]:gsub("{1}", function() return detail end)
    if inGame then
        Controls.Notice:SetHide(false)
        Controls.NoticeText:SetText(words)
        if remaking then
            Controls.Veil:SetHide(false)
            local _, height = UIManager:GetScreenSizeVal()
            Controls.Notice:SetOffsetVal(0, math.floor(height / 2) - 60)
        end
    else
        Controls.Panel:SetHide(false)
        Controls.Message:SetText(words)
        Controls.Return:SetHide(not waits[code])
    end
end

local function poll()
    local text = data.GetValue("state") or ""
    -- The client changes this twice a second. A value left by an earlier
    -- session stays still, so it never opens a panel or loads a game.
    if text == last then
        silent = silent + PERIOD
        if shown and silent >= STALE then
            shown = false
            hide()
        end
        return
    end
    local first = last == nil
    last, silent = text, 0
    if first then return end
    local lines = {}
    for line in (text .. "\n"):gmatch("(.-)\n") do lines[#lines+1] = line end
    local _, phase, ask, id, path, code, detail = unpack(lines)
    -- This game is about to close. Only the next one may answer.
    if not detail or leaving and id == leaving then return end
    shown = true
    -- Tell the client where this script runs. That is how it notices that a player left.
    if ask ~= "" and ask ~= answered then
        answered = ask
        data.SetValue("seen", ask .. "|" .. (inGame and "game" or "menu"))
    end
    if phase == "load" then
        load(id, path)
    elseif phase == "show" then
        show(code, detail)
    else
        hide()
    end
end

if not inGame then
    Controls.Title:SetText(zh and "多人對局" or "Multiplayer match")
    Controls.ReturnText:SetText(zh and "回到對局" or "Return to the match")
    Controls.Return:RegisterCallback(Mouse.eLClick, function()
        -- A changing value lets the client see each separate press.
        pressed = (pressed or 0) + 1
        data.SetValue("pressed", tostring(last):match("^%d+") .. "|" .. pressed)
    end)
    Controls.Exit:RegisterCallback(Mouse.eLClick, function() Events.UserRequestClose() end)
    -- EUI's main menu starts over on Escape. Not behind this panel.
    ContextPtr:SetInputHandler(function(message, key)
        return shown and message == KeyEvents.KeyDown and key == Keys.VK_ESCAPE or false
    end)
end

-- This map is finished. Its End Turn button no longer does anything.
LuaEvents.MatchRemake.Add(function() remaking = true end)

-- Notices.lua reports each vote. Everyone keeps playing meanwhile.
local voteEnds
local function answerVote(word)
    Controls.VoteYes:SetHide(true)
    Controls.VoteNo:SetHide(true)
    Game.MatchSendChat(word, -1)
end
Controls.VoteYes:RegisterCallback(Mouse.eLClick, function() answerVote("/yes") end)
Controls.VoteNo:RegisterCallback(Mouse.eLClick, function() answerVote("/no") end)
Controls.VoteYesText:SetText(zh and "同意" or "Yes")
Controls.VoteNoText:SetText(zh and "反對" or "No")
LuaEvents.MatchVote.Add(function(text, seconds, asked)
    voteEnds = text and inGame and seconds
    Controls.Vote:SetHide(not voteEnds)
    if not voteEnds then return end
    Controls.VoteText:SetText(text)
    Controls.VoteLeft:SetText(math.ceil(voteEnds) .. "s")
    Controls.VoteYes:SetHide(not asked)
    Controls.VoteNo:SetHide(not asked)
end)

ContextPtr:SetUpdate(function(delta)
    if voteEnds then
        voteEnds = voteEnds - delta
        Controls.VoteLeft:SetText(math.max(0, math.ceil(voteEnds)) .. "s")
        -- The server ends every vote. This only covers a lost connection.
        if voteEnds < -3 then
            voteEnds = nil
            Controls.Vote:SetHide(true)
        end
    end
    elapsed = elapsed + delta
    if elapsed < PERIOD then return end
    elapsed = 0
    poll()
end)
hide()
