// Copyright (c) 2026 Alan Wang
// Hold an eligible local End Turn control before any native side effects.
#include "CvGameCoreDLLPCH.h"
#include "BoundSeat.h"
#include "MissionGate.h"
#include "TurnGate.h"
#include "Regency.h"
#include "CvPlayer.h"
#include "CvTypes.h"
#include "CvUnit.h"
#include "Lua/CvLuaSupport.h"
#include <winsock2.h>
#pragma comment(lib, "ws2_32.lib")

namespace TurnGate
{
    // Civ V plays an absent player's seat in the AI phase. Register that seat only after the AI finished and the human phase has begun.
    bool delegated(int owner)
    {
        if (!BoundSeat::isSeat(owner)) return false;
        CvGame& game = GC.getGame();
        const CvPlayer& player = GET_PLAYER((PlayerTypes)owner);
        if (!player.isAlive() || player.isTurnActive() || !Regency::active(owner))
            return false;
        bool human = false;
        for (int i = 0; BoundSeat::isSeat(i); ++i) {
            const CvPlayer& other = GET_PLAYER((PlayerTypes)i);
            if (i == owner || !other.isAlive() || !other.isHuman()) continue;
            if (other.isTurnActive()) return true;
            human = true;
        }
        if (human) return false;
        // When every player delegates, wait for all AI players, including minors.
        return !game.getNumGameTurnActive();
    }

    int isDelegated(lua_State* L)
    {
        lua_pushboolean(L, delegated(luaL_checkint(L, 1)));
        return 1;
    }

    namespace
    {
        int sequence = 0, turn = -1, seat = -1, control = NO_CONTROL;
        bool releasing = false, sent = false, granted = false, restoredHold = false;
        int journalTurn = -1, completions = 0;
        int expiring = -1, keptOpen = -1;
        DWORD expiredAt = 0;
        // End Turn clicked before an earlier order was settled. It follows that order.
        int early = NO_CONTROL, earlyTurn = -1;
        DWORD earlyAt = 0;

        struct Request { int sequence, turn, seat, control; };
        SOCKET channel = INVALID_SOCKET;

        bool localSeat()
        {
            const int id = BoundSeat::settings().seat;
            return BoundSeat::active() && id == GC.getGame().getActivePlayer() && GET_PLAYER((PlayerTypes)id).isHuman();
        }

        void connectRelay(int port)
        {
            WSADATA data;
            if (port < 1 || port > 65535 || WSAStartup(MAKEWORD(2,2), &data)) return;
            channel = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
            sockaddr_in address = {};
            address.sin_family = AF_INET;
            address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
            address.sin_port = htons((u_short)port);
            u_long nonblocking = 1;
            if (channel != INVALID_SOCKET && !ioctlsocket(channel, FIONBIO, &nonblocking) &&
                !connect(channel, (sockaddr*)&address, sizeof(address))) return;
            if (channel != INVALID_SOCKET) closesocket(channel);
            channel = INVALID_SOCKET;
            WSACleanup();
        }

        void arm(int id)
        {
            sequence = id;
            turn = GC.getGame().getGameTurn();
            seat = GC.getGame().getActivePlayer();
            control = NO_CONTROL;
            granted = sent = restoredHold = false;
        }

        // The engine sends these on every End Turn message. A server game has none.
        void refresh(bool others = false)
        {
            ICvUserInterface2* ui = GC.GetEngineUserInterface();
            ui->PublishEndTurnDirty();
            if (others) ui->PublishRemotePlayerTurnEnd();
        }

        void submit(int requested)
        {
            const bool first = control == NO_CONTROL;
            control = requested;
            if (first) refresh();
            if (channel != INVALID_SOCKET) {
                Request order = { sequence, turn, seat, control };
                send(channel, (const char*)&order, sizeof(order), 0);
            }
        }

        bool current()
        {
            CvGame& game = GC.getGame();
            return sequence && turn == game.getGameTurn() && seat == game.getActivePlayer() &&
                   (GET_PLAYER((PlayerTypes)seat).isTurnActive() || delegated(seat));
        }

        const MissionData* queuedMove(CvUnit* unit)
        {
            if (!unit || !unit->ReadyToAuto() || unit->IsBusy() || unit->isDelayedDeath()) return NULL;
            const MissionData* head = unit->GetHeadMissionData();
            if (!head) return NULL;
            // Dig completion posts a mandatory choice and cancels End Turn. A city
            // ordered on an earlier turn asks for its first production. Finish
            // both before any seat can cross the turn barrier.
            if ((head->eMissionType == CvTypes::getMISSION_BUILD() &&
                 head->iData1 == GC.getInfoTypeForString("BUILD_ARCHAEOLOGY_DIG")) ||
                head->eMissionType == CvTypes::getMISSION_FOUND()) return head;
            // Civ V continues an automated unit's route on every game.
            if (unit->IsAutomated()) return NULL;
            if (head->eMissionType != CvTypes::getMISSION_MOVE_TO() ||
                unit->at(head->iData1, head->iData2)) return NULL;
            return head;
        }
    }

    // Only the first registration of a newly loaded process comes here.
    // The server's save already includes the journaled first completion.
    // Re-present our original request to the helper without another click.
    void restore()
    {
        const BoundSeat::Settings& s = BoundSeat::settings();
        if (!s.completed) return;
        journalTurn = s.turn;
        completions = s.completed;
        if (!s.held && !(completions & (1 << s.seat))) return;
        arm(s.turn + 1);
        restoredHold = s.held != 0;
        sent = !restoredHold;
        connectRelay(s.turnPort);
        submit(CONTROL_ENDTURN);
    }

    bool waiting()
    {
        // The game can report an AI turn before its automatic receipt has
        // been sent. A player click in that interval must still be ignored.
        return BoundSeat::active() && ((turn == GC.getGame().getGameTurn() && control != NO_CONTROL) ||
            Regency::active(BoundSeat::settings().seat));
    }

    // As in Civ V, a player can go on after End Turn until everyone has finished.
    bool reopens()
    {
        const BoundSeat::Settings& s = BoundSeat::settings();
        if (!waiting() || granted || restoredHold || BoundSeat::expired() || Regency::active(s.seat)) return false;
        for (int i = 0; BoundSeat::isSeat(i); ++i)
            if (i != s.seat && GET_PLAYER((PlayerTypes)i).isAlive() &&
                (journalTurn != GC.getGame().getGameTurn() || !(completions & (1 << i)))) return true;
        return false;
    }

    void repeatRequest()
    {
        // Repeat only the held datagram. A restored completion still needs
        // to register its return address even when locally marked sent.
        if (current() && control != NO_CONTROL && !granted) submit(control);
    }

    bool record(int gameTurn, int owner, int requested)
    {
        if (!BoundSeat::active() || gameTurn != GC.getGame().getGameTurn() ||
            !BoundSeat::isSeat(owner) || (requested != CONTROL_ENDTURN && requested != CONTROL_FORCEENDTURN))
            return false;
        if (owner == BoundSeat::settings().seat && (!current() || requested != control)) return false;
        if (gameTurn != journalTurn) {
            journalTurn = gameTurn;
            completions = 0;
        }
        if (completions & (1 << owner)) return false;
        completions |= 1 << owner;
        refresh(true);
        return true;
    }

    // The journal gives the seat its turn back, on every copy at the same point.
    bool reopen(int gameTurn, int owner, bool button)
    {
        if (!BoundSeat::active() || gameTurn != GC.getGame().getGameTurn() || gameTurn != journalTurn ||
            !BoundSeat::isSeat(owner) || allDone() || !(completions & (1 << owner))) return false;
        completions &= ~(1 << owner);
        if (owner == BoundSeat::settings().seat) {
            // A new number keeps late replies to the first End Turn apart from the next one.
            if (current()) sequence += 1 << 16;
            control = NO_CONTROL;
            sent = restoredHold = false;
            // Without this the option to end turns automatically would end it again at once.
            if (button) keptOpen = gameTurn;
        }
        refresh(true);
        return true;
    }

    bool localDone()
    {
        return BoundSeat::active() ? (turn == GC.getGame().getGameTurn() && sent) : gDLL->HasSentTurnComplete();
    }

    bool allDone()
    {
        if (!BoundSeat::active()) return gDLL->HasReceivedTurnAllCompleteFromAllPlayers();
        if (!localDone() || !granted || journalTurn != turn || turn != GC.getGame().getGameTurn() ||
            !(completions & (1 << seat))) return false;
        // Only an actual SDK elimination can release another seat. An
        // unconnected player or one without a city still has a turn.
        for (int i = 0; BoundSeat::isSeat(i); ++i)
            if (!(completions & (1 << i)) && GET_PLAYER((PlayerTypes)i).isAlive()) return false;
        return true;
    }

    bool allFor(int id)
    {
        return BoundSeat::active() && BoundSeat::isSeat(id) ? allDone() :
               gDLL->HasReceivedTurnAllComplete((PlayerTypes)id);
    }

    bool received(int id)
    {
        if (!BoundSeat::active() || !BoundSeat::isSeat(id)) return gDLL->HasReceivedTurnComplete((PlayerTypes)id);
        if (id == BoundSeat::settings().seat) return localDone();
        return journalTurn == GC.getGame().getGameTurn() && (completions & (1 << id)) != 0;
    }

    // The same test for a new click, which can still take back this player's own End Turn.
    bool closed(int id)
    {
        return received(id) && !(BoundSeat::active() && id == BoundSeat::settings().seat && reopens());
    }

    void reset()
    {
        journalTurn = -1;
        completions = 0;
        granted = false;
        if (channel != INVALID_SOCKET) {
            closesocket(channel);
            channel = INVALID_SOCKET;
            WSACleanup();
        }
        sequence = 0;
        control = NO_CONTROL;
        releasing = sent = restoredHold = false;
        expiring = keptOpen = earlyTurn = -1;
    }

    // A route from this turn goes on like one from an earlier turn. The unit takes a step
    // or asks for a new order. It never attacks an enemy that has come onto its goal.
    // Routes left by the AI, which played for this player, can also carry its permission to
    // attack on the way, declare war or ignore danger. The player's own routes have none.
    void proceed(CvUnit& unit)
    {
        const int turn = GC.getGame().getGameTurn();
        for (int i = 0; i < unit.GetLengthMissionQueue(); ++i) {
            MissionData* leg = const_cast<MissionData*>(unit.GetMissionData(i));
            if (!leg) continue;
            if (leg->iPushTurn == turn) leg->iPushTurn = turn - 1;
            if (leg->eMissionType == CvTypes::getMISSION_MOVE_TO()) leg->iFlags = 0;
        }
        unit.AutoMission();
    }

    const MissionData* pendingRoute(int owner, int id)
    {
        CvPlayer& player = GET_PLAYER((PlayerTypes)owner);
        if (!player.isHuman() || !player.isTurnActive() || player.isEndTurn()) return NULL;
        return queuedMove(player.getUnit(id));
    }

    bool holdAuto(int selected)
    {
        if (BoundSeat::waiting()) return true;
        CvGame& game = GC.getGame();
        const int owner = BoundSeat::settings().seat;
        if (!BoundSeat::active() || owner != game.getActivePlayer()) return false;
        CvPlayer& player = GET_PLAYER((PlayerTypes)owner);
        if (!player.isTurnActive() || player.isEndTurn()) return false;
        int index = 0;
        for (CvUnit* unit = player.firstUnit(&index); unit; unit = player.nextUnit(&index)) {
            if (selected >= 0 && selected != unit->GetID()) continue;
            const MissionData* head = queuedMove(unit);
            if (!head) continue;
            // Hold End Turn until this route has a journal receipt. A unit can also
            // stop with movement left on a route from this turn, as when it began
            // with more than its maximum. Civ V continues it here in the same way.
            MissionGate::submitResume(owner, unit->GetID(), head->iData1, head->iData2, head->iPushTurn);
            return true;
        }
        return false;
    }

    // The queued route of one unit, as the order to continue it.
    int autoOrder(lua_State* L)
    {
        CvGame& game = GC.getGame();
        const int owner = luaL_checkint(L, 1), id = luaL_checkint(L, 2);
        if (!getenv("MATCH_CORE") || !game.isNetworkMultiPlayer() || !BoundSeat::isSeat(owner)) return 0;
        const MissionData* head = pendingRoute(owner, id);
        if (!head) return 0;
        lua_pushinteger(L, game.getGameTurn());
        lua_pushinteger(L, owner);
        lua_pushinteger(L, id);
        lua_pushinteger(L, head->iData1);
        lua_pushinteger(L, head->iData2);
        lua_pushinteger(L, head->iPushTurn);
        lua_pushinteger(L, 0); // proceed() drops the AI's flags
        return 7;
    }

    static void keep(int requested)
    {
        // Pressing again must not put off the notice that it still waits.
        if (early == NO_CONTROL || earlyTurn != GC.getGame().getGameTurn()) earlyAt = GetTickCount();
        early = requested;
        earlyTurn = GC.getGame().getGameTurn();
    }

    void forget()
    {
        early = NO_CONTROL;
    }

    bool hold(int requested, bool manual)
    {
        if (!manual && BoundSeat::active() && keptOpen == GC.getGame().getGameTurn()) return true;
        // Shift+Enter can reach this branch while the normal button is disabled.
        if (BoundSeat::active() && (MissionGate::finished() || MissionGate::choicePending())) {
            // Auto-end retries on its own. A click made since End Turn was
            // sent takes the turn back anyway.
            if (manual && !releasing && !MissionGate::finished()) keep(requested);
            return true;
        }
        if (BoundSeat::active() && MissionGate::showUnitChoice(manual)) return true;
        if (holdAuto()) {
            // A queued route settles first. An approved End Turn re-enters
            // here without another click.
            if (manual && BoundSeat::active() && !waiting()) {
                if (BoundSeat::waiting()) MissionGate::orderNotice(GC.getGame().getActivePlayer(), "opening");
                else keep(requested);
            }
            return true;
        }
        if (!current()) {
            CvGame& game = GC.getGame();
            if (!BoundSeat::active()) return false;
            if (!localSeat() || !GET_PLAYER(game.getActivePlayer()).isTurnActive()) return BoundSeat::active();
            if (localDone()) return true;
            arm(game.getGameTurn() + 1);
            if (channel == INVALID_SOCKET) connectRelay(BoundSeat::settings().turnPort);
        }
        if (sent) return channel != INVALID_SOCKET || localDone();
        if (releasing && requested == control) {
            sent = true;
            return BoundSeat::active(); // Keep a local receipt out of the native send path.
        }
        if (control == NO_CONTROL) {
            // Ctrl+Space and Enter use the same normal SDK checks. Keep the
            // alternate shortcut on the same receipt as the button.
            submit(BoundSeat::active() && requested == CONTROL_ENDTURN_ALT ? CONTROL_ENDTURN : requested);
            // As after a native End Turn, the next click on the map is no move or attack.
            if (manual && BoundSeat::active()) GC.GetEngineUserInterface()->setInterfaceMode(INTERFACEMODE_SELECTION);
        }
        return true;
    }

    static bool approve(const Request& reply)
    {
        if (!current() || control == NO_CONTROL || sent || localDone() ||
            reply.sequence != sequence || reply.turn != turn || reply.seat != seat ||
            reply.control != control) return false;
        // A held seat has already passed the SDK checks in its old game.
        // This turn has no new opening. Advancement still requires both
        // journal entries and the helper's matching paired grant.
        // A completed AI turn has no active human control to invoke. Once the
        // server's clock runs out, open prompts no longer hold the turn.
        if (restoredHold || BoundSeat::expired() || delegated(seat)) {
            sent = true;
            refresh(true);
            return true;
        }
        // Re-run the SDK's blocker checks. Only the original control
        // reaching hold() again can become a local receipt or native completion.
        releasing = true;
        GC.getGame().doControl((ControlTypes)control);
        releasing = false;
        if (sent) refresh(true);
        return sent;
    }

    // Time is up. Finish queued routes as the End Turn button would, then
    // send its request. Production and other open choices wait for next turn.
    static void expire()
    {
        CvGame& game = GC.getGame();
        if (!BoundSeat::expired() || BoundSeat::waiting() || waiting() || MissionGate::finished() ||
            MissionGate::automating() || MissionGate::choicePending()) return;
        CvPlayer& player = GET_PLAYER((PlayerTypes)BoundSeat::settings().seat);
        if (!player.isAlive() || !player.isTurnActive()) return;
        if (expiring != game.getGameTurn()) {
            expiring = game.getGameTurn();
            expiredAt = GetTickCount();
        }
        // A route which cannot settle must not keep the other players waiting.
        if (GetTickCount() - expiredAt < 8000u && (player.hasBusyUnitOrCity() || holdAuto())) return;
        if (!current()) {
            arm(game.getGameTurn() + 1);
            if (channel == INVALID_SOCKET) connectRelay(BoundSeat::settings().turnPort);
        }
        submit(CONTROL_FORCEENDTURN);
    }

    // Send a kept End Turn once the orders and routes before it have settled.
    static void follow()
    {
        CvGame& game = GC.getGame();
        if (early == NO_CONTROL) return;
        const bool late = GetTickCount() - earlyAt >= 8000u;
        bool open = earlyTurn == game.getGameTurn() && !MissionGate::finished();
        if (open && !late && (BoundSeat::waiting() || MissionGate::automating() || MissionGate::choicePending())) return;
        // The order before it can also have been the one that took back an earlier End Turn.
        open = open && !waiting();
        if (open && !late && (GET_PLAYER((PlayerTypes)BoundSeat::settings().seat).hasBusyUnitOrCity() || holdAuto())) return;
        const ControlTypes control = (ControlTypes)early;
        early = NO_CONTROL;
        if (open && late) MissionGate::orderNotice(BoundSeat::settings().seat, "endPending");
        else if (open) game.doControl(control);
    }

    void update()
    {
        expire();
        MissionGate::sendKept();
        follow();
        // Keep the ordinary journal and both state checks. Only the SDK's
        // completed regency can supply this seat's receipt without a click.
        if (BoundSeat::active() && !BoundSeat::waiting() && !current() && !MissionGate::finished() &&
            delegated(BoundSeat::settings().seat)) {
            arm(GC.getGame().getGameTurn() + 1);
            if (channel == INVALID_SOCKET) connectRelay(BoundSeat::settings().turnPort);
            submit(CONTROL_ENDTURN);
        }
        // The SDK refuses End Turn while automated units are still to move.
        // Leave the grant in the socket for the next frame.
        if (channel == INVALID_SOCKET || MissionGate::automating()) return;
        struct Grant { Request order; int both; } reply;
        const int size = recv(channel, (char*)&reply, sizeof(reply), 0);
        if (size == sizeof(Request)) approve(reply.order);
        // A matching paired grant can also deliver a lost local receipt.
        // AllDone still needs every completion in the ordered journal.
        if (!BoundSeat::active() || size != sizeof(Grant) || !current() || control == NO_CONTROL ||
            reply.order.sequence != sequence || reply.order.turn != turn ||
            reply.order.seat != seat || reply.order.control != control) return;
        if (reply.both == 1) granted = sent || approve(reply.order);
        // A refusal can release only an outstanding choice. A completion in
        // the journal needs an order of its own to be taken back.
        else if (reply.both == 0 && !sent && (journalTurn != turn || !(completions & (1 << seat)))) {
            if (!MissionGate::choicePending()) MissionGate::orderNotice(seat, "turn");
            control = NO_CONTROL;
            restoredHold = false;
            refresh();
        }
    }

}
