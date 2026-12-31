-- Copyright (c) 2026 Alan Wang
-- The server's messages in the chat. rules.py and commands.py send a code with
-- some values, and each player reads it in the language of their game, English
-- or Chinese. {1} is the first value. {player1} is the name of the player whose
-- seat the first value holds. A message that starts with - is only for the chat
-- log and shows no alert.
local matchNotices = {
    pause = { "{player1} paused the match. Type /unpause to continue.", "{player1}暫停了對局。輸入 /unpause 即可繼續。" },
    unpause = { "{player1} resumed the match.", "{player1}恢復了對局。" },
    hold = { "{player1} disconnected. The match waits up to {2} seconds for them. Type /unpause to go on now.",
             "{player1}已斷線。對局最多暫停 {2} 秒等待其返回。輸入 /unpause 立即繼續。" },
    back = { "{player1} is back. The match goes on.", "{player1}已返回，對局繼續。" },
    away = { "{player1} is away. The server ended their turn.", "{player1}已離線，由伺服器結束其回合。" },
    regent = { "{player1} has not returned. From next turn a Deity AI plays for them until they do.",
               "{player1}尚未返回。從下一回合起由神級電腦代為行動，直到其返回。" },
    returned = { "{player1} is back and plays again from next turn.", "{player1}已返回，下一回合起恢復控制。" },
    rescue = { "{player1}'s game no longer matches the server. It is loading the match again by itself.",
               "{player1}的遊戲與伺服器不一致，正在自動重新載入對局。" },
    stuck = { "{player1}'s game keeps differing from the server and has stopped loading the match.",
              "{player1}的遊戲多次與伺服器不一致，已停止自動載入。" },
    eliminated = { "{player1} is the last player left and wins the match.", "只剩下{player1}，贏得了這場對局。" },
    gone = { "{player1} is offline and did not get your private message.", "{player1}目前離線，沒有收到你的私訊。" },
    busy = { "Wait for the current vote to finish.", "請等目前的表決結束。" },
    novote = { "There is no vote for you to answer.", "目前沒有需要你表決的事項。" },
    late = { "A remake is only possible before turn {1}.", "只能在第 {1} 回合前重開。" },
    unknown = { "Unknown command. Type /help to see them all.", "沒有這個指令。輸入 /help 查看全部指令。" },
    help = { "-/pause, /unpause: stop or continue[NEWLINE]/remake: vote for a new map[NEWLINE]/yes, /no: answer a vote[NEWLINE]/who: what everyone is doing",
             "-/pause、/unpause　暫停或繼續[NEWLINE]/remake　表決重開[NEWLINE]/yes、/no　回應表決[NEWLINE]/who　查看每位玩家的狀態" },
}

-- Each vote by the name that commands.py gives it: the question, and what its result is about.
local matchVotes = {
    remake = { { "Remake the map?", "the remake" }, { "是否重開？", "重開" } },
}

local matchStates = {
    computer = { "played by AI", "電腦代打" }, playing = { "playing", "行動中" }, done = { "turn ended", "已結束回合" },
    loading = { "loading", "載入中" }, away = { "offline", "離線" },
}

-- Messages that need more than a sentence. Each gets the language, 1 or 2, and the values.
local matchSpecial = {}

function matchSpecial.vote(lang, name, starter, have, need, left, asked)
    local question = matchVotes[name][lang][1]
    -- The buttons at the top of the screen
    LuaEvents.MatchVote(question .. "  " .. have .. "/" .. need, tonumber(left), asked == "1")
    return question .. (lang == 1 and " " .. have .. "/" .. need .. " votes, " .. left .. " seconds left. Type /yes or /no."
        or "　" .. have .. "/" .. need .. " 票，剩餘 " .. left .. " 秒。輸入 /yes 或 /no。")
end

local function result(english, chinese)
    return function(lang, name)
        LuaEvents.MatchVote()
        local words = matchVotes[name][lang][2]
        return lang == 1 and "The vote on " .. words .. english or words .. "表決" .. chinese
    end
end
matchSpecial.passed = result(" passed.", "通過。")
matchSpecial.rejected = result(" did not pass.", "未通過。")
matchSpecial.expired = result(" ran out of time.", "逾時，已取消。")

function matchSpecial.who(lang, list)
    local rows = {}
    for player, state in list:gmatch("(%d+):(%a+)") do
        rows[#rows+1] = matchPlayerName(tonumber(player), Game.MatchServerStatus()) .. (lang == 1 and ": " or "：") .. matchStates[state][lang]
    end
    return "-" .. table.concat(rows, lang == 1 and "; " or "；")
end

-- The words for one message, and whether they also need an alert.
local function matchNotice(text)
    local lang = Locale.GetCurrentLanguage().Type:upper() == "ZH_HANT_HK" and 2 or 1
    local values = {}
    for value in (text .. "|"):gmatch("(.-)|") do values[#values+1] = value end
    local code = table.remove(values, 1)
    local words
    if matchSpecial[code] then
        words = matchSpecial[code](lang, unpack(values))
    elseif matchNotices[code] then
        words = matchNotices[code][lang]:gsub("{player(%d)}", function(i)
            return matchPlayerName(tonumber(values[tonumber(i)]), Game.MatchServerStatus())
        end):gsub("{(%d)}", function(i) return values[tonumber(i)] end)
    else
        return nil
    end
    return words:gsub("^%-", ""), words:sub(1, 1) ~= "-"
end
