// Copyright (c) 2026 Alan Wang
// SPDX-License-Identifier: GPL-3.0-only
// Included in civ5-headless's HHNewGame.cpp. One real BNW DLL per process.
namespace
{
    int HostSeed(lua_State* L)
    {
        HHNewGameInterfaces& game = *static_cast<HHNewGameInterfaces*>(lua_touserdata(L, lua_upvalueindex(1)));
        ICvRandom1* current = game.pGame->GetRandomNumberGenerator();
        lua_pushnumber(L, current->GetSeed());
        current->Destroy();
        return 1;
    }

    int HostSelect(lua_State* L)
    {
        HHNewGameInterfaces& game = *static_cast<HHNewGameInterfaces*>(lua_touserdata(L, lua_upvalueindex(1)));
        int id = luaL_checkint(L, 1);
        ICvPlayer1* player = game.pGame->GetPlayer(game.pPreGame->activePlayer());
        ICvUnit1* unit = player ? player->GetUnit(id) : NULL;
        if (unit) {
            game.pGame->SelectUnit(unit, true, false, false);
            unit->Destroy();
        }
        if (player) player->Destroy();
        lua_pushboolean(L, unit != NULL);
        return 1;
    }

    int HostNativeSends(lua_State* L)
    {
        HHNewGameInterfaces& game = *static_cast<HHNewGameInterfaces*>(lua_touserdata(L, lua_upvalueindex(1)));
        lua_pushinteger(L, game.pEngine->HostNativeSends());
        return 1;
    }

    int HostMission(lua_State* L)
    {
        HHNewGameInterfaces& game = *static_cast<HHNewGameInterfaces*>(lua_touserdata(L, lua_upvalueindex(1)));
        int unit = luaL_checkint(L, 1);
        MissionTypes mission = (MissionTypes)luaL_checkint(L, 2);
        int x = luaL_checkint(L, 3), y = luaL_checkint(L, 4);
        PlayerTypes owner = (PlayerTypes)luaL_optint(L, 5, game.pPreGame->activePlayer());
        ICvNetMessageHandler1* orders = game.pContext->GetNetMessageHandler();
        if (!orders) return luaL_error(L, "Missing mission handler");
        orders->ResponsePushMission(owner, unit, mission, x, y, 0, false);
        orders->Destroy();
        return 0;
    }

    int HostAutoMission(lua_State* L)
    {
        HHNewGameInterfaces& game = *static_cast<HHNewGameInterfaces*>(lua_touserdata(L, lua_upvalueindex(1)));
        const PlayerTypes owner = (PlayerTypes)luaL_checkint(L, 1);
        const int id = luaL_checkint(L, 2);
        ICvNetMessageHandler1* orders = game.pContext->GetNetMessageHandler();
        if (!orders) return luaL_error(L, "Missing mission handler");
        orders->ResponseAutoMission(owner, id);
        orders->Destroy();
        return 0;
    }

    // Every living human must end the turn. The slot of an eliminated player
    // is closed, and computer players never send a completion.
    unsigned HostLivingSeats(HHNewGameInterfaces& game)
    {
        unsigned living = 0;
        for (int i = 0; i < 8; ++i) {
            if (game.pPreGame->slotStatus((PlayerTypes)i) != SS_TAKEN) continue;
            ICvPlayer1* player = game.pGame->GetPlayer((PlayerTypes)i);
            if (player->IsAlive()) living |= 1u << i;
            player->Destroy();
        }
        return living;
    }

    int HostReady(lua_State* L)
    {
        HHNewGameInterfaces& game = *static_cast<HHNewGameInterfaces*>(lua_touserdata(L, lua_upvalueindex(1)));
        lua_pushboolean(L, game.pEngine->HasReceivedTurnComplete((PlayerTypes)luaL_checkint(L, 1)));
        return 1;
    }

    int HostComplete(lua_State* L)
    {
        HHNewGameInterfaces& game = *static_cast<HHNewGameInterfaces*>(lua_touserdata(L, lua_upvalueindex(1)));
        game.pEngine->HostTurnComplete((PlayerTypes)luaL_checkint(L, 1));
        game.pEngine->HostTurnAllComplete(HostLivingSeats(game));
        return 0;
    }

    int HostReopen(lua_State* L)
    {
        HHNewGameInterfaces& game = *static_cast<HHNewGameInterfaces*>(lua_touserdata(L, lua_upvalueindex(1)));
        lua_pushboolean(L, game.pEngine->HostTurnReopen((PlayerTypes)luaL_checkint(L, 1)));
        return 1;
    }

    int HostTurnAllComplete(lua_State* L)
    {
        HHNewGameInterfaces& game = *static_cast<HHNewGameInterfaces*>(lua_touserdata(L, lua_upvalueindex(1)));
        lua_pushboolean(L, game.pEngine->HostTurnAllComplete(HostLivingSeats(game)));
        return 1;
    }

    void HostFrame(HHNewGameInterfaces& game, HHNewGameResult& result)
    {
        game.pEngine->SetInGameCoreUpdate(true);
        game.pGame->Update();
        game.pEngine->SetInGameCoreUpdate(false);
        game.pEngine->EndOfUpdate();
        HHDeliverNetMessages(game);
        NotificationAdded(game);
        HHGetProfiles().RunHook(*game.pScripts, "ui-frame", NULL);
        ShowQueuedPopups(game, result);
        HumanTurnFrame(game);
        ++result.iUpdates;
    }

    bool HostBusyUnit(HHNewGameInterfaces& game)
    {
        const unsigned living = HostLivingSeats(game);
        for (int i = 0; i < 8; ++i) {
            if (!(living & (1u << i))) continue;
            ICvPlayer1* player = game.pGame->GetPlayer((PlayerTypes)i);
            const bool busy = player->HasBusyUnit();
            player->Destroy();
            if (busy) return true;
        }
        return false;
    }

    bool HostRun(HHNewGameInterfaces& game, HHNewGameResult& result)
    {
        if (getenv("MATCH_NETWORK_GAME")) game.pPreGame->setGameType(GAME_NETWORK_MULTIPLAYER);
        const char* seat = getenv("MATCH_SEAT");
        if (seat) game.pPreGame->setActivePlayer((PlayerTypes)0);
        HHScriptSystem& scripts = *game.pScripts;
        lua_State* L = HHLuaCreateUIContext(scripts, "InGame", false);
        if (!L) { result.error = "InGame context unavailable"; return false; }
        const luaL_Reg functions[] = {
            {"HostSeed", HostSeed}, {"HostSelect", HostSelect}, {"HostNativeSends", HostNativeSends}, {"HostMission", HostMission},
            {"HostReady", HostReady}, {"HostAutoMission", HostAutoMission}, {"HostComplete", HostComplete},
            {"HostReopen", HostReopen}, {"HostTurnAllComplete", HostTurnAllComplete}
        };
        for (size_t i = 0; i < sizeof(functions) / sizeof(functions[0]); ++i) {
            lua_pushlightuserdata(L, &game);
            lua_pushcclosure(L, functions[i].func, 1);
            lua_setglobal(L, functions[i].name);
        }
        if (!scripts.RunFile(L, HHGetPaths().run + "worker.lua"))
        {
            result.error = "Cannot load worker.lua";
            return false;
        }
        HHFireUIEvent(scripts, "LoadScreenClose", std::string());
        game.pGame->SetPausePlayer(NO_PLAYER);
        HHDeliverNetMessages(game);
        result.iStartTurn = game.pGame->GetGameTurn();
        // The server's game advances only on request. A test player's game also
        // runs its frames while nothing asks for anything, as on a real screen.
        HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
        const bool live = getenv("MATCH_LIVE_FRAMES") && GetFileType(input) == FILE_TYPE_PIPE;
        if (live) setvbuf(stdin, NULL, _IONBF, 0);
        DWORD frame = GetTickCount();
        char line[4096]; // A trade can list many items and a name is in hexadecimal.
        for (;;)
        {
            if (live) {
                DWORD available = 0;
                while (PeekNamedPipe(input, NULL, 0, NULL, &available, NULL) && !available) {
                    const DWORD now = GetTickCount();
                    if (now - frame >= 16) {
                        HostFrame(game, result);
                        frame = now - frame < 32 ? frame + 16 : now;
                    } else Sleep(1);
                }
                if (!available) break;
            }
            if (!fgets(line, sizeof(line), stdin)) break;
            line[strcspn(line, "\r\n")] = 0;
            if (!strcmp(line, "close")) break;
            // Queue each test gesture ahead of time. Windows can wake the
            // two idle pipe readers a timer tick apart. Neither the mission
            // clock nor the network helper sees this requested time.
            if (live && !strncmp(line, "at ", 3)) {
                char* command;
                const double at = strtod(line + 3, &command);
                LARGE_INTEGER clock, rate;
                QueryPerformanceFrequency(&rate);
                QueryPerformanceCounter(&clock);
                if (*command != ' ' || at - clock.QuadPart * 1000.0 / rate.QuadPart > 1000) {
                    puts("ERROR invalid test gesture time");
                    fflush(stdout);
                    continue;
                }
                memmove(line, command + 1, strlen(command + 1) + 1);
                const LONGLONG deadline = (LONGLONG)(at * rate.QuadPart / 1000.0);
                while (clock.QuadPart < deadline) {
                    if (deadline - clock.QuadPart > rate.QuadPart / 50) Sleep(1);
                    else SwitchToThread();
                    QueryPerformanceCounter(&clock);
                }
            }
            if (!strcmp(line, "seat save")) {
                // The retail network-save menu would create a native lobby.
                // Serialize a local load with the real human slots and room
                // marker. Only this private copy uses the local game type.
                const char* room = getenv("MATCH_ROOM");
                if (!room || strlen(room) != 32 || !seat || strcmp(seat, "server") ||
                    game.pPreGame->gameType() != GAME_NETWORK_MULTIPLAYER) {
                    puts("ERROR expected the dedicated game");
                    fflush(stdout);
                    continue;
                }
                const CvString name = game.pPreGame->gameName();
                const bool internet = game.pPreGame->isInternetGame();
                const std::string marker = std::string("C5M-") + room;
                game.pPreGame->setGameName(CvString(marker.c_str()));
                game.pPreGame->setGameType(GAME_SINGLE_PLAYER);
                const bool saved = HHSaveNamed("Client");
                game.pPreGame->setGameType(GAME_NETWORK_MULTIPLAYER);
                game.pPreGame->setInternetGame(internet);
                game.pPreGame->setGameName(name);
                ICvRandom1* current = game.pGame->GetRandomNumberGenerator();
                if (saved) printf("REPLY {\"turn\":%d,\"seed\":%lu}\n", game.pGame->GetGameTurn(), current->GetSeed());
                else puts("ERROR client save failed");
                current->Destroy();
                fflush(stdout);
                continue;
            }
            // Read another player's report without advancing the simulation.
            int other = 0;
            const char* const report = "match view ";
            const size_t size = strlen(report);
            if (seat && !strcmp(seat, "server") && !strncmp(line, report, size) &&
                line[size] >= '1' && line[size] <= '7' && !line[size+1]) other = line[size] - '0';
            if (other) game.pPreGame->setActivePlayer((PlayerTypes)other);
            else if (strncmp(line, "match view", 9)) HostFrame(game, result);
            if (!strcmp(line, "save"))
            {
                if (HHSaveNamed("Server")) puts("REPLY saved");
                else puts("ERROR save failed");
            }
            else
            {
                lua_getglobal(L, "HostRequest");
                lua_pushstring(L, line);
                int status = lua_pcall(L, 1, 1, 0);
                if (other) game.pPreGame->setActivePlayer((PlayerTypes)0);
                std::string response(lua_tostring(L, -1));
                lua_pop(L, 1);
                HHDeliverNetMessages(game);
                // A warrior can already be on the destination while its SDK
                // activity is still MISSION. Finish the move before End Turn
                // or a comparison, regardless of how many UI reads each seat made.
                if (!status && (!strncmp(line, "match found ", 11) || !strncmp(line, "match resume ", 12))) {
                    for (int tick = 0; HostBusyUnit(game); ++tick) {
                        if (tick == 2000) {
                            status = 1;
                            response = "Unit still busy after resolving a human move";
                            break;
                        }
                        HostFrame(game, result);
                    }
                }
                fprintf(stdout, "%s %s\n", status ? "ERROR" : "REPLY", response.c_str());
            }
            fflush(stdout);
        }
        result.iTurnsPlayed = game.pGame->GetGameTurn();
        return true;
    }
}
