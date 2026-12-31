// Copyright (c) 2026 Alan Wang
#include "CvGameCoreDLLPCH.h"
#include "Regency.h"
#include "BoundSeat.h"
#include "MissionGate.h"
#include "CvGameCoreUtils.h"
#include "CvPlayerAI.h"
#include "CvTeam.h"

// BNW saves three spare integers with every game. The first holds one bit for
// each seat: who Civ V plays this turn, and from the next turn on. The second
// is the turn of the last change.
static const int NEXT = 8, SEATS = 255;

bool Regency::active(int seat)
{
    const CvGame& game = GC.getGame();
    const int state = game.m_iUnused1;
    if (!state || seat < 0 || seat >= BoundSeat::MAX_SEATS) return false;
    return ((game.getElapsedGameTurns() > game.m_iUnused2 ? state >> NEXT : state) >> seat & 1) != 0;
}

bool Regency::apply(int seat, int kind)
{
    if (!BoundSeat::isSeat(seat) || (kind != BACK && kind != ABSENT) || !GET_PLAYER((PlayerTypes)seat).isAlive()) return false;
    CvGame& game = GC.getGame();
    int now = 0, next = game.m_iUnused1 >> NEXT & SEATS;
    for (int i = 0; i < BoundSeat::MAX_SEATS; ++i) now |= active(i) << i;
    next = kind == BACK ? next & ~(1 << seat) : next | 1 << seat;
    game.m_iUnused1 = now | next << NEXT;
    game.m_iUnused2 = game.getElapsedGameTurns();
    return true;
}

bool Regency::holdsPeace(int seat, int other)
{
    return other >= 0 && other < MAX_MAJOR_CIVS && active(seat);
}

CvHandicapInfo& Regency::handicap(int seat)
{
    if (active(seat)) return *GC.getHandicapInfo((HandicapTypes)GC.getInfoTypeForString("HANDICAP_DEITY"));
    return GC.getGame().getHandicapInfo();
}

int Regency::order(lua_State* L)
{
    lua_pushboolean(L, MissionGate::isServer() && apply(luaL_checkint(L, 1), luaL_checkint(L, 2)));
    return 1;
}

// What the last order for this seat said.
int Regency::kind(lua_State* L)
{
    const int seat = luaL_checkint(L, 1);
    lua_pushinteger(L, !BoundSeat::isSeat(seat) ? BACK :
        GC.getGame().m_iUnused1 >> (NEXT + seat) & 1 ? ABSENT : BACK);
    return 1;
}
