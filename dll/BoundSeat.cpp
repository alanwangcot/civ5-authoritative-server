// Copyright (c) 2026 Alan Wang
// A prepared local save supplies the existing human slots. Civ V's own
// single-player loader owns the process. Only this game core runs a multiplayer game.
#include "CvGameCoreDLLPCH.h"
#include "BoundSeat.h"
#include "MissionGate.h"
#include "CvPreGame.h"
#include "CvMap.h"
#include "CvPlayer.h"
#include "CvTeam.h"
#include "Lua/CvLuaSupport.h"

namespace BoundSeat
{
    namespace
    {
        Settings current = {};
        int announcedTurn = -1, openedTurn = -1;
        LONGLONG opens = 0;
        struct Clock { int turn, length, flags; LONGLONG at; } clock = {};
        enum { PAUSED = 1, EXPIRED = 2 };

        double milliseconds()
        {
            LARGE_INTEGER now, frequency;
            QueryPerformanceFrequency(&frequency);
            QueryPerformanceCounter(&now);
            return now.QuadPart * 1000.0 / frequency.QuadPart;
        }

        bool assignment(const char* marker, int turn, unsigned long seed, Settings& out)
        {
            // Steam starts the game in its own environment. The helper
            // publishes only the assignment for this process and this save.
            char name[48];
            sprintf_s(name, sizeof(name), "Local\\Civ5Match.Seat.%lu", GetCurrentProcessId());
            HANDLE file = OpenFileMappingA(FILE_MAP_READ, FALSE, name);
            if (!file) return false;
            const Settings* data = (const Settings*)MapViewOfFile(file, FILE_MAP_READ, 0, 0, sizeof(Settings));
            CloseHandle(file);
            if (!data) return false;
            const bool match = data->turn == turn &&
                data->seed == seed && !memcmp(data->room, marker + 4, 32);
            if (match) out = *data;
            UnmapViewOfFile(data);
            return match;
        }
    }

    bool load()
    {
        reset();
        CvGame& game = GC.getGame();
        // Only CvGame::Read calls this. DX11 sets GAME_LOADED later than
        // the SDK host. The helper's assignment must match this exact save.
        if (CvPreGame::gameType() != GAME_SINGLE_PLAYER || game.isOption(GAMEOPTION_NEW_RANDOM_SEED) ||
            CvPreGame::isPitBoss()) return false;
        const char* marker = CvPreGame::gameName().GetCString();
        if (!marker || strncmp(marker, "C5M-", 4) || strlen(marker + 4) != 32 ||
            strspn(marker + 4, "0123456789abcdef") != 32) return false;
        Settings s = {};
        if (!assignment(marker, game.getGameTurn(), game.getJonRand().getSeed(), s) ||
            s.seats < 2 || s.seats > MAX_SEATS || s.sequence <= 0 ||
            s.seat < 0 || s.seat >= s.seats || s.missionPort <= 0 || s.missionPort > 65535 ||
            s.turnPort <= 0 || s.turnPort > 65535) return false;
        // The last player to end a turn is held until every game agrees.
        const int all = (1 << s.seats) - 1;
        if (s.completed < 0 || s.completed >= all ||
            (s.held && (s.held != 1 || s.completed != (all ^ (1 << s.seat))))) return false;
        // An elimination closes that player's native slot before the match
        // ends. The assigned survivor must still own a human slot.
        for (int i = 0; i < MAX_MAJOR_CIVS; ++i) {
            const PlayerTypes p = (PlayerTypes)i;
            if (i < s.seats && i != s.seat && CvPreGame::slotStatus(p) == SS_CLOSED) continue;
            if (i < s.seats ? CvPreGame::slotStatus(p) != SS_TAKEN : CvPreGame::isHuman(p)) return false;
        }
        current = s;
        return true;
    }

    void reset()
    {
        current.sequence = 0;
        announcedTurn = openedTurn = -1;
        memset(&clock, 0, sizeof(clock));
    }

    void setClock(int turn, unsigned low, int high, int length, int flags)
    {
        if (!active()) return;
        const bool before = paused();
        clock.turn = turn;
        clock.at = ((LONGLONG)high << 32) | low;
        clock.length = length;
        clock.flags = flags;
        // Buttons read the held state. Redraw them when it changes.
        if (before != paused()) GC.GetEngineUserInterface()->setDirty(GameData_DIRTY_BIT, true);
    }

    bool paused() { return active() && (clock.flags & PAUSED); }

    bool expired()
    {
        return active() && (clock.flags & EXPIRED) && clock.turn == GC.getGame().getGameTurn();
    }

    // Milliseconds left and the full length, or nothing on an untimed turn.
    int turnClock(lua_State* L)
    {
        if (!active()) return 0;
        lua_pushboolean(L, paused());
        if (clock.length <= 0 || clock.turn != GC.getGame().getGameTurn()) return 1;
        const double left = paused() ? (double)clock.at : clock.at - milliseconds();
        lua_pushnumber(L, left > 0 ? left : 0);
        lua_pushinteger(L, clock.length);
        return 3;
    }

    bool announce(int turn, unsigned low, int high)
    {
        if (high < 0 || (!high && !low)) return false;
        const LONGLONG target = ((LONGLONG)high << 32) | low;
        if (announcedTurn == turn) return target == opens;
        announcedTurn = turn;
        opens = target;
        return true;
    }

    // Check the same monotonic clock as the helper on each input, including
    // clicks between game updates. No early choice gets a place in the queue.
    bool waiting()
    {
        if (!active()) return false;
        if (paused()) return true;
        const int turn = GC.getGame().getGameTurn();
        if (openedTurn == turn) return false;
        if (announcedTurn != turn) return true;
        return milliseconds() < opens;
    }

    void update()
    {
        if (!active() || openedTurn == GC.getGame().getGameTurn() || waiting()) return;
        const bool loaded = openedTurn < 0 && GC.getGame().getGameTurn() == current.turn;
        openedTurn = GC.getGame().getGameTurn();
        if (loaded) {
            MissionGate::restoreCaptures();
            MissionGate::showUnitChoice(true);
        }
        // Refresh the controls once, even when the player has been idle.
        GC.GetEngineUserInterface()->setDirty(GameData_DIRTY_BIT, true);
    }

    bool active() { return current.sequence != 0; }

    // The server and the test clients have no assignment. A computer player
    // is not a seat, and an eliminated player keeps theirs.
    bool isSeat(int id)
    {
        if (id < 0 || id >= MAX_SEATS) return false;
        if (active()) return id < current.seats;
        return CvPreGame::slotStatus((PlayerTypes)id) != SS_COMPUTER && GET_PLAYER((PlayerTypes)id).isEverAlive();
    }

    int seats()
    {
        int count = 0;
        while (isSeat(count)) ++count;
        return count;
    }

    int countSeats(lua_State* L)
    {
        lua_pushinteger(L, seats());
        return 1;
    }

    const Settings& settings() { return current; }
}
