# Copyright (c) 2026 Alan Wang
"""The turn clock, pauses, absent players, votes and the end of a match.

The game core still decides every order. This file decides when a turn's time
is up, whose turn the server finishes, and when the players end the match.
commands.py holds what players can type in the chat.
"""
import asyncio
import json
import os
from time import perf_counter
from types import SimpleNamespace

import commands

PAUSED, EXPIRED = 1, 2  # Flags of the clock shown in the game
TICK = .25  # Seconds
# A link that drops at the last second gets a moment to return. A player whose
# game is loading gets longer. After time is up, a connected game has GRACE to
# finish its queued routes and close its own turn. All in ms.
RETURNING, LOADING, GRACE = 5000, 90000, 30000
# A game that still runs, but which everyone has waited for this long, loads the match again.
# One that hangs loses its connection after 30 seconds, see GameLink.cs. It counts as absent.
SILENT = 90000
VOTE = 30000  # A vote that has not passed by then is cancelled.
BACK, ABSENT = 0, 1  # Who plays a seat from the next turn on: its player, or Civ V until they return


def ms():
    return perf_counter() * 1000


class MatchRules:
    def __init__(self, match, settings):
        self.match = match
        self.timer = settings["timer"]  # Civ V's automatic length, a number of seconds, or 0 for none
        self.remake_before = settings["remakeBefore"]
        self.wait = settings["wait"] * 1000
        match.log.execute("CREATE TABLE IF NOT EXISTS rules (name TEXT PRIMARY KEY, value TEXT)")
        match.log.execute("CREATE TABLE IF NOT EXISTS stand_in (sequence INTEGER PRIMARY KEY, seat INTEGER)")
        saved = {name: json.loads(value) for name, value in match.log.execute("SELECT name, value FROM rules")}
        self.paused = saved.get("paused", False)
        self.expired_turn = saved.get("expired", -1)
        self.standing = saved.get("standing", [-1, []])  # A turn and the seats the server is finishing in it
        self.over = saved.get("over")
        self.regents = None  # The game itself remembers who plays each seat.
        self.vote = None  # The one running vote
        # How long each player has been gone, whom the others stopped waiting for, whom the match waits for now
        self.away, self.skipped, self.missing = {}, set(), set()
        self.left_at, self.loading, self.silent = {}, {}, {}
        self.length = self.left = self.deadline = None
        self.expired_at, self.ticked = 0, ms()
        self.closing = None
        self.done = asyncio.Event()

    def save(self, name, value):
        with self.match.log as log:
            log.execute("INSERT OR REPLACE INTO rules VALUES (?, ?)", (name, json.dumps(value)))

    def start(self):
        self.task = asyncio.get_running_loop().create_task(self.run())

    async def run(self):
        try:
            while not self.done.is_set():
                await self.tick()
                await asyncio.sleep(TICK)
        except Exception as error:
            # As with a lost game core, match.py restarts from the journal.
            print(f"Match rules stopped: {error!r}", flush=True)
            self.match.undo(error)
            os._exit(70)

    async def tick(self):
        m = self.match
        if self.regents is None and not self.over:
            self.regents = m.game.send("match view regents")
        if self.over:
            self.close()
            return
        if m.result:
            self.end("victory", m.result["team"], victory=m.result["victory"])
            return
        if len(m.living) < 2:
            self.end("eliminated", *m.living)
            return
        self.end_vote()
        self.find_silent()
        self.find_missing()
        self.run_clock()
        if self.present():
            m.try_open()
            m.release_held()
            self.hand_over()
            if self.expired and not self.halted:
                await self.finish_turn()
            self.close_absent()

    # Who is here

    def present(self):
        """Seats to wait for: connected, loading, or gone for only a moment."""
        now = ms()
        return (set(self.match.joined) |
                {i for i, at in self.loading.items() if now - at < LOADING} |
                {i for i, at in self.left_at.items() if now - at < RETURNING})

    @property
    def halted(self):
        """Nobody can act: a player paused the match or it is waiting for one."""
        return self.paused or bool(self.missing)

    def find_missing(self):
        """Stop the match for a player who has gone, but not for long."""
        m, now = self.match, ms()
        passed, self.ticked = now - self.ticked, now
        absent = m.living - m.joined
        for seat in self.away.keys() - absent:
            del self.away[seat]
        self.skipped &= self.away.keys()
        # Time counts only while someone is there to wait, and not during a player's own pause.
        if m.joined and not self.paused:
            for seat in absent:
                if now - self.loading.get(seat, -LOADING) >= LOADING:
                    self.away[seat] = self.away.get(seat, 0) + passed
        # The first turn opens only once everyone has arrived, so it needs no pause until then.
        # A turn that a player has already ended goes on without them.
        waited = absent - m.completed - self.skipped - {i for i, kind in enumerate(self.regents or ()) if kind}
        missing = {i for i in waited if RETURNING <= self.away.get(i, 0) < RETURNING + self.wait
                   and (m.turn != m.first or m.open_at is not None)}
        before, self.missing = self.missing, missing
        for seat in sorted(missing - before):
            self.notice("hold", seat, int((RETURNING + self.wait - self.away[seat]) / 1000))
        for seat in sorted((before - missing) & m.joined):
            self.notice("back", seat)
        if bool(missing) != bool(before) and not self.paused:
            self.expired_at = 0
            self.run_clock()
            self.publish()

    def find_silent(self):
        """A turn opens and closes only once every connected game agrees. One that never answers must not stop the match."""
        m, now = self.match, ms()
        ready = m.verified if m.held is not None else m.completed | m.ready_at.keys() if m.open_at is None and m.ready_at else None
        waited = set() if ready is None else m.living & m.joined - ready
        self.silent = {seat: self.silent.get(seat, now) for seat in waited}
        for seat, since in list(self.silent.items()):
            if now - since >= SILENT:
                del self.silent[seat]
                m.send(m.clients[seat], m.rescue(seat, m.sequence, "silent"))

    def settled(self):
        """Nothing is waiting for a decision, so the server may act for a seat."""
        m = self.match
        return m.window is None and m.held is None and not m.result and not self.halted and m.open_at is not None

    def hand_over(self):
        """A Deity AI plays for whoever is gone, until they return."""
        m = self.match
        if not self.settled():
            return
        for seat in sorted(m.living):
            gone = seat not in m.joined and (seat in self.skipped or self.away.get(seat, 0) >= RETURNING + self.wait)
            if gone and not self.regents[seat]:
                self.regent(seat, ABSENT, "regent")
            elif seat in m.joined and self.regents[seat]:
                self.regent(seat, BACK, "returned")

    def regent(self, seat, kind, notice):
        self.match.regent(seat, kind)
        self.regents[seat] = kind
        self.notice(notice, seat)

    def close_absent(self):
        """End the turn of a seat Civ V has played, or one that only its absent player could go on with."""
        m, here, turn = self.match, self.present(), self.match.turn
        for seat in sorted(m.living - m.completed - here):
            if not self.regents[seat]:
                continue
            if m.turn != turn or not self.settled() or ms() < m.open_at:
                return
            waiting = (m.living & here) - m.completed
            if m.game.send(f"match view delegated {seat}") or m.joined & m.living and not waiting:
                self.stand_in(seat)

    def joined(self, seat):
        self.left_at.pop(seat, None)
        self.loading.pop(seat, None)
        self.publish([seat])

    def loads(self, seat):
        # A new copy of the game already includes anything the server did for this player.
        self.loading[seat] = ms()
        turn, seats = self.standing
        if seat in seats:
            seats.remove(seat)
            self.save("standing", self.standing)

    def disconnected(self, seat, playing):
        self.loading.pop(seat, None)
        if playing:
            self.left_at[seat] = ms()

    def stands_in(self, seat):
        return self.standing[0] == self.match.turn and seat in self.standing[1]

    def replaced(self, seat, sequence):
        """Whether the server has acted for this player since their running game last heard from it."""
        return self.stands_in(seat) or self.match.log.execute(
            "SELECT 1 FROM stand_in WHERE seat=? AND sequence>?", (seat, sequence)).fetchone() is not None

    # The clock

    @property
    def expired(self):
        return self.expired_turn == self.match.turn

    def opened(self):
        # Every game has this turn's opening time. An announced clock never restarts.
        if self.length is not None or self.match.turn == self.match.first or not self.timer:
            return
        seconds = self.match.game.send("match view clock") if self.timer == "auto" else self.timer
        if not seconds:
            return
        self.length = seconds * 1000
        self.left = 0 if self.expired else self.length + max(0, self.match.open_at - ms())
        self.run_clock()

    def advanced(self):
        self.length = self.left = self.deadline = None

    def run_clock(self):
        if self.length is None:
            return
        stopped = self.halted or not self.match.joined
        if stopped and self.deadline is not None:
            self.left, self.deadline = max(0, self.deadline - ms()), None
        elif not stopped and self.deadline is None:
            self.deadline = ms() + self.left
            self.publish()
        if self.deadline is not None and not self.expired and ms() >= self.deadline:
            self.expired_turn = self.match.turn
            self.save("expired", self.expired_turn)
            self.expired_at = ms()
            print(f"Time is up on turn {self.match.turn}", flush=True)
            self.publish()

    def publish(self, seats=None):
        at = self.left if self.deadline is None else self.deadline
        flags = (PAUSED if self.halted else 0) | (EXPIRED if self.expired else 0)
        self.tell(dict(timer=[self.match.turn, int(at or 0), int(self.length or 0), flags]), seats)

    async def finish_turn(self):
        m = self.match
        turn = m.turn
        self.expired_at = self.expired_at or ms()
        waiting = m.living - m.completed
        if ms() - self.expired_at >= GRACE and m.held is None:
            # Connected, but not answering. The other players should not wait.
            for seat in sorted(waiting & m.joined):
                print(f"Seat {seat} did not close turn {turn}", flush=True)
                m.joined.discard(seat)
                m.clients[seat].transport.abort()
        for seat in sorted(waiting - self.present()):
            while m.window is not None:
                await m.window_closed(ms())
            # Another order may have settled during that wait.
            if m.turn != turn or m.result or m.held is not None or not self.expired or self.halted:
                return
            if seat in m.living - m.completed - self.present():
                self.stand_in(seat)

    def stand_in(self, seat):
        """Close an absent player's turn as their own game would: finish routes, leave choices for later."""
        m = self.match
        if not self.stands_in(seat):
            seats = self.standing[1] if self.standing[0] == m.turn else []
            self.standing = [m.turn, sorted({*seats, seat})]
            self.save("standing", self.standing)
            if not self.regents[seat]:
                self.notice("away", seat)
        for route in m.game.send(f"match view routes {seat}"):
            m.resume_for(seat, " ".join(map(str, route)))
            if m.result:
                return
        m.order(seat, dict(turn=m.turn, action="complete"))

    # Messages and commands

    def tell(self, message, seats=None):
        for i in list(self.match.joined) if seats is None else seats:
            if i in self.match.clients:
                self.match.send(self.match.clients[i], message)

    def notice(self, code, *values, seats=None):
        """A message in every player's chat. ui/Notices.lua has the words for each code."""
        self.tell(dict(sender=-2, chat="|".join(map(str, (code, *values)))), seats)

    def say(self, seat, text):
        """Handle a chat line that is a command."""
        found = commands.find(text)
        if found is None:
            return False
        run, rest = found
        if not self.over:
            run(self, seat, rest)
        return True

    # Votes

    def ask(self, name, seat, passed, *, group=None, least=2):
        """Start a vote called NAME, or agree to the same one. PASSED() runs once more than half agree.

        GROUP is who may vote, by default everyone. Only connected players
        count, but never fewer than LEAST votes pass.
        """
        if self.vote is None:
            self.vote = SimpleNamespace(name=name, group=set(group or range(self.match.seats)), least=least,
                                        passed=passed, starter=seat, yes=set(), no=set(), ends=ms() + VOTE)
        elif self.vote.name != name:
            self.notice("busy", seats=[seat])
            return
        self.cast(seat, True)

    def cast(self, seat, agree):
        v = self.vote
        if v is None or seat not in v.group:
            self.notice("novote", seats=[seat])
            return
        (v.yes if agree else v.no).add(seat)
        (v.no if agree else v.yes).discard(seat)
        # Count only on a new vote. A player who drops out never passes one.
        here = v.group & self.match.joined
        have, need = len(v.yes & here), max(v.least, len(here) // 2 + 1)
        if have >= need:
            self.vote = None
            self.notice("passed", v.name)
            v.passed()
        elif not agree and len(here - v.no) < need:
            self.vote = None
            self.notice("rejected", v.name)
        else:
            left = max(1, round((v.ends - ms()) / 1000))
            for i in sorted(self.match.joined):
                asked = i in v.group and i not in v.yes | v.no
                self.notice("vote", v.name, v.starter, have, need, left, int(asked), seats=[i])

    def end_vote(self):
        if self.vote and ms() >= self.vote.ends:
            self.notice("expired", self.vote.name)
            self.vote = None

    # The end

    def end(self, reason, winner=None, **more):
        """End the match for good. After the reason "remake", match.py goes on with a new map."""
        m = self.match
        self.over = dict(reason=reason, turn=m.turn, winner=winner, **more)
        self.save("over", self.over)
        print("Match over", json.dumps(self.over), flush=True)
        if reason == "eliminated" and winner is not None:
            self.notice(reason, winner)
        # Let the last order and its state checks arrive before ending the
        # sessions. A victory first shows Civ V's own screen.
        self.closing = ms() + {"victory": 60000, "eliminated": 5000}.get(reason, 0)

    def close(self):
        # A match restarted after its end has nothing left to deliver.
        if self.closing is None or not self.match.joined or ms() >= self.closing:
            self.tell(dict(over=self.over))
            self.done.set()
