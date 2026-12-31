// Copyright (c) 2026 Alan Wang
#pragma once

class CvUnit;
struct lua_State;
struct MissionData;

namespace TurnGate
{
    bool delegated(int owner);
    int isDelegated(lua_State* L);
    void restore();
    bool waiting();
    bool reopens();
    void forget();
    void repeatRequest();
    bool record(int turn, int owner, int control);
    bool reopen(int turn, int owner, bool button);
    bool localDone();
    bool received(int id);
    bool closed(int id);
    bool allDone();
    bool allFor(int id);
    void reset();
    void update();
    bool hold(int control, bool manual = false);
    const MissionData* pendingRoute(int owner, int id);
    bool holdAuto(int selected = -1);
    void proceed(CvUnit& unit);
    int autoOrder(lua_State* L);
}
