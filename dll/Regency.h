// Copyright (c) 2026 Alan Wang
#pragma once

class CvHandicapInfo;
struct lua_State;

// Civ V plays the seat of someone who left. The server's journal hands a seat
// over and back, always from the next turn, and the state lives in the save.
struct Regency
{
    enum Kind { BACK, ABSENT };
    static bool active(int seat);
    static bool apply(int seat, int kind);
    // These computer players leave war and peace between people alone.
    static bool holdsPeace(int seat, int other);
    static CvHandicapInfo& handicap(int seat);
    static int order(lua_State* L);
    static int kind(lua_State* L);
};
