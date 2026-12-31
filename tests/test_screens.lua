-- Copyright (c) 2026 Alan Wang
-- The match screen and the chat texts, with stand-ins for Civ V's controls.
-- Run it from the repository with Lua 5.1: lua5.1 tests/test_screens.lua
local language, stored, alerts, log, loads, sent, menuCalls, screens

local function equal(got, wanted, what)
    if got ~= wanted then error((what or "") .. ": got " .. tostring(got) .. ", expected " .. tostring(wanted), 2) end
end

local function event()
    local handlers = {}
    return setmetatable({ Add = function(f) handlers[#handlers+1] = f end },
        { __call = function(_, ...) for _, f in ipairs(handlers) do f(...) end end })
end

local function control()
    local c = { hidden = false }
    function c:SetHide(v) self.hidden = v end
    function c:SetText(v) self.text = v end
    function c:SetOffsetVal() end
    function c:RegisterCallback(_, f) self.click = f end
    return c
end

-- What both kinds of script find in Civ V
local function world(lang)
    language, stored, alerts, log, loads, sent, menuCalls = lang, {}, {}, {}, {}, {}, {}
    local env = {
        Modding = { OpenUserData = function(name, version)
            equal(name .. version, "Civ5 Match1")
            return { GetValue = function(k) return stored[k] end, SetValue = function(k, v) stored[k] = v end }
        end, CanLoadSavedGame = function(path) return path == "wrong rules" and 1 or 0 end },
        Locale = { GetCurrentLanguage = function() return { Type = language } end },
        LuaEvents = setmetatable({}, { __index = function(t, k) t[k] = event() return t[k] end }),
        GameEvents = { MatchChat = event(), MatchOrderNotice = event() },
        Events = { GameplayAlertMessage = function(text) alerts[#alerts+1] = text end,
            PlayerChoseToLoadGame = function(path) loads[#loads+1] = path end, UserRequestClose = function() menuCalls.close = true end },
        PreGame = { GetFileHeader = function(path) return path ~= "missing" and { GameType = 0 } or nil end,
            SetInternetGame = function(v) menuCalls.internet = v end, SetGameType = function(v) menuCalls.type = v end },
        GameTypes = { GAME_SINGLE_PLAYER = 0 }, KeyEvents = { KeyDown = 1 }, Keys = { VK_ESCAPE = 27 }, Mouse = { eLClick = 1 },
        ChatTargetTypes = { CHATTARGET_PLAYER = 0 }, g_iChatTeam = -1, g_iChatPlayer = -1,
        UIManager = { SetUICursor = function() end, GetScreenSizeVal = function() return 1920, 1080 end },
        Network = { SendChat = function() error("The chat went to Civ V's own lobby") end },
        Game = { MatchSendChat = function(text, to) sent[#sent+1] = text .. ">" .. to return true end, MatchServerStatus = function() return 0 end },
        OnChat = function(from, to, text, target) log[#log+1] = { from, to, text, target } end,
    }
    return setmetatable(env, { __index = _G })
end

local function run(env, names, first)
    local parts = { first or "" }
    for _, name in ipairs(names) do
        local file = assert(io.open("ui/" .. name, "rb"))
        parts[#parts+1] = file:read("*a")
        file:close()
    end
    local chunk = assert(loadstring(table.concat(parts, "\n"), "=" .. table.concat(names, "+")))
    setfenv(chunk, env)()
end

-- One copy of the match screen, in the menu or in a running game
local function screen(env, inGame)
    local s = { controls = setmetatable({}, { __index = function(t, k) t[k] = control() return t[k] end }) }
    env.Controls = s.controls
    env.ContextPtr = { SetInputHandler = function(_, f) s.input = f end, SetUpdate = function(_, f) s.update = f end }
    run(env, { "MatchScreen.lua" }, "local inGame = " .. tostring(inGame))
    local beat = 0
    -- What GameData.Show writes
    function s.say(phase, ask, id, path, code, detail)
        beat = beat + 1
        stored.state = table.concat({ beat, phase, ask, id, path, code, detail or "" }, "\n")
        s.update(.5)
    end
    return s
end

local tests = {}

function tests.joining()
    local env = world("en_US")
    stored.state = "7\nload\n\nold-1\nold save\n\n"
    local menu = screen(env, false)
    menu.update(.5)
    equal(#loads, 0, "A value from an earlier session")
    equal(menu.controls.Panel.hidden, true)
    menu.say("show", "abc", "", "", "connecting")
    equal(stored.seen, "abc|menu")
    equal(menu.controls.Panel.hidden, false)
    equal(menu.controls.Message.text, "Connecting to the match…")
    equal(menu.controls.Return.hidden, true)
    menu.say("show", "", "", "", "unreachable", "match.example.org")
    equal(menu.controls.Message.text, "Can't reach match.example.org yet. Trying again…")
    equal(menu.input(1, 27), true, "Escape stays in front of EUI's menu")
    menu.say("load", "", "abc-1", "Match.Civ5Save", "")
    menu.say("load", "", "abc-1", "Match.Civ5Save", "")
    equal(table.concat(loads, ","), "Match.Civ5Save", "Each request loads once")
    equal(menuCalls.type, 0)
    equal(menuCalls.internet, false)
    -- The new game reads the same request.
    local game = screen(env, true)
    game.update(.5)
    game.say("load", "", "abc-1", "Match.Civ5Save", "")
    equal(#loads, 1)
    game.say("close", "abc-2", "", "", "")
    equal(stored.seen, "abc-2|game")
    equal(game.controls.Panel.hidden, true)
end

function tests.returning()
    local menu = screen(world("ZH_HANT_HK"), false)
    menu.update(.5)
    menu.say("show", "abc-3", "", "", "left")
    equal(menu.controls.Message.text, "你已離開對局。")
    equal(menu.controls.Return.hidden, false)
    menu.controls.Return.click()
    local first = stored.pressed
    menu.controls.Return.click()
    assert(first and stored.pressed ~= first, "Each press is a new value")
    menu.controls.Exit.click()
    equal(menuCalls.close, true)
    -- The client is gone, so its last value stays the same.
    for _ = 1, 12 do menu.update(.5) end
    equal(menu.controls.Panel.hidden, true)
    equal(menu.input(1, 27), false)
end

function tests.refused_save()
    for _, path in ipairs({ "missing", "wrong rules" }) do
        local menu = screen(world("en_US"), false)
        menu.update(.5)
        menu.say("load", "", "abc-1", path, "")
        equal(stored.failed, "abc-1")
        equal(#loads, 0)
    end
end

function tests.remake()
    local env = world("en_US")
    local game = screen(env, true)
    run(env, { "ServerName.lua", "Notices.lua", "ServerChat.lua" })
    stored.names = "Ann\nB[COLOR_RED]b"
    game.update(.5)
    env.GameEvents.MatchChat(-2, "vote|remake|1|1|2|30|1", -1)
    equal(game.controls.Vote.hidden, false)
    equal(game.controls.VoteYes.hidden, false)
    game.update(1)
    equal(game.controls.VoteLeft.text, "29s")
    game.controls.VoteYes.click()
    equal(sent[1], "/yes>-1")
    env.GameEvents.MatchChat(-2, "passed|remake", -1)
    equal(game.controls.Vote.hidden, true)
    equal(alerts[#alerts], "The vote on the remake passed.")
    game.say("show", "", "", "", "remake")
    equal(game.controls.Veil.hidden, false)
    equal(game.controls.NoticeText.text, "Remake: the server is creating the new map…")
    game.say("load", "", "abc-2", "Match.Civ5Save", "")
    equal(#loads, 1)
    equal(game.controls.Veil.hidden, false, "The finished map stays covered")
    equal(menuCalls.type, nil, "A running game leaves the menu's settings alone")
end

function tests.lost_vote()
    local env = world("en_US")
    local game = screen(env, true)
    env.LuaEvents.MatchVote("Remake the map?", 5, false)
    equal(game.controls.VoteYes.hidden, true)
    for _ = 1, 9 do game.update(1) end
    equal(game.controls.Vote.hidden, true)
end

function tests.notices()
    -- Every message, in both languages, with a name that holds Civ's markup
    local messages = { "pause|0", "unpause|1", "hold|1|120", "back|1", "away|1", "regent|1", "returned|1", "rescue|1", "stuck|1",
        "eliminated|1", "gone|1", "busy", "novote", "late|20", "unknown", "help", "vote|remake|0|1|2|30|1", "passed|remake",
        "rejected|remake", "expired|remake", "who|0:playing,1:computer,2:done,3:loading,4:away" }
    for _, lang in ipairs({ "en_US", "ZH_HANT_HK" }) do
        local env = world(lang)
        stored.names = "Ann\nB[COLOR_RED]b"
        run(env, { "ServerName.lua", "Notices.lua", "ServerChat.lua", "OrderFeedback.lua" })
        for i, text in ipairs(messages) do
            env.GameEvents.MatchChat(-2, text, -1)
            equal(#log, i, text)
            local words = log[i][3]
            assert(not words:find("[{}]") and not words:find("COLOR_RED]", 1, true) and words:sub(1, 1) ~= "-", words)
            assert(lang == "en_US" or words:find("[\128-\255]"), words)
        end
        equal(#alerts, #messages - 2, "Answers to /help and /who show no alert")
        env.GameEvents.MatchOrderNotice("shift", 1)
        env.GameEvents.MatchOrderNotice("shift", 500)
        equal(#alerts, #messages - 1, "The same refusal shows once")
    end
    equal(log[2][3], "B［COLOR_RED］b恢復了對局。")
end

function tests.chat()
    local env = world("en_US")
    stored.names = "Ann\nBob"
    run(env, { "ServerName.lua", "Notices.lua", "ServerChat.lua" })
    env.GameEvents.MatchChat(1, "hi [NEWLINE]", -1)
    env.GameEvents.MatchChat(1, "secret", 0)
    equal(table.concat(log[1], "|"), "1|-1|hi ［NEWLINE］|-1")
    equal(table.concat(log[2], "|"), "1|0|secret|0")
    env.GameEvents.MatchChat(-1, "", -1)
    equal(alerts[1], "Message not sent. Check your connection to the server.")
    local pings
    env.LuaEvents.MatchPings.Add(function(text) pings = text end)
    env.GameEvents.MatchChat(-2, "ping|12|-1", -1)
    equal(pings, "ping|12|-1")
    equal(#log, 2)
end

local failed = 0
for name, test in pairs(tests) do
    local ok, problem = xpcall(test, debug.traceback)
    print((ok and "ok    " or "FAIL  ") .. name .. (ok and "" or "\n" .. problem))
    failed = failed + (ok and 0 or 1)
end
os.exit(failed)
