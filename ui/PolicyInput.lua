-- Copyright (c) 2026 Alan Wang
-- Bind only this popup. Unassigned games retain the native sender.
local matchChange
local policyNetwork = Network
local Network = setmetatable({}, {__index = policyNetwork})
function Network.SendUpdatePolicies(item, isPolicy, acquire)
    if not Game.MatchSubmitPolicy(item, isPolicy, acquire) then
        return policyNetwork.SendUpdatePolicies(item, isPolicy, acquire)
    end
end
function Network.SendChangeIdeology()
    if Game.MatchServerStatus() == nil then return policyNetwork.SendChangeIdeology() end
    if matchChange then
        Game.MatchSubmitIdeology(unpack(matchChange))
        matchChange = nil
    end
end
