# Copyright (c) 2026 Alan Wang
"""One match. The server's own game core decides every order, and every player's game repeats them.

match.py starts this with the match's folder. The journal there holds each
accepted order, so a restart loses nothing. docs/protocol.md describes the
messages.
"""
import asyncio
from base64 import b64encode
from contextlib import ExitStack, suppress
import json
import os
from pathlib import Path
from random import Random
import shutil
import sqlite3
import sys
from time import perf_counter
from uuid import uuid4

from core import GameCore
import orders
from repair import gaps, local_differences, next_seed
from rules import MatchRules
import seats
from windows import HALF, TARGET, WINDOW, admit, midpoint, order

# An order that moves units is followed by the updates that let them arrive.
MOVES = {"steps", "resume", "disband", "unitmission", "automate", "routeto", "sametype"}
# Delayed deaths and movement must settle on the same frame after a restart.
SETTLE = {"build", "pillage", "goody", "returncivilian", "archaeology", "upgrade", "traderoute", "rebase", "expend",
          "spaceship", "prophet", "spread", "purge", "buyout", "deal", "unitpresent"}
# The answer to these if the game core refuses them: the player's game tries again by itself.
RETRIED = {"found", "research"}
# Chat for no single player. A seat number is a private message.
EVERYONE = -1
# A player's game loads the server's state this often within this time. Then it is left out.
RESCUES, RESCUE_TIME = 4, 600_000
CHECKPOINT = 10  # Turns between the saves that a restart begins from
# The tables of the journal. See docs/how-it-works.md.
JOURNAL = """
CREATE TABLE IF NOT EXISTS saved_match (room TEXT, build TEXT, seed BLOB, first INTEGER);
CREATE TABLE IF NOT EXISTS orders (sequence INTEGER PRIMARY KEY, turn INTEGER, command TEXT, advance INTEGER,
                                   pre_seed INTEGER, targets TEXT, waiting TEXT);
CREATE TABLE IF NOT EXISTS checkpoint (sequence INTEGER PRIMARY KEY, turn INTEGER, build TEXT, save BLOB);
CREATE TABLE IF NOT EXISTS elimination (sequence INTEGER, seat INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS pending_completion (turn INTEGER PRIMARY KEY, seat INTEGER);
CREATE TABLE IF NOT EXISTS pending_window (sequence INTEGER PRIMARY KEY, turn INTEGER);
CREATE TABLE IF NOT EXISTS failed_order (turn INTEGER, command TEXT);
"""


def ms():
    # Python 3.12's Windows monotonic clock can tick only every 15.625 ms.
    return perf_counter() * 1000


def send(stream, data):
    stream.write(json.dumps(data, separators=(",", ":")).encode() + b"\n")


class Match:
    # What the game core is working on, until the journal has it. Orders it failed on.
    deciding, refused = None, frozenset()
    send = staticmethod(send)

    def __init__(self, folder, settings, launch=GameCore):
        self.folder, self.launch = Path(folder), launch
        self.names = [player["name"] for player in settings["players"]]
        self.game = self.result = self.window = self.recovery = None
        self.resources = ExitStack()
        # By seat: open connections, those that have joined, the last differences that nothing corrects, recent rescues
        self.clients, self.joined, self.strange, self.rescues = {}, set(), {}, {}
        # By seat: presence updates still without an answer, and the last round trip in ms
        self.pulse, self.asked, self.pings = None, {}, {}
        self.contested = {}  # Choices waiting for the end of their time window
        self.sequence, self.apart = 0, {}
        self.log = sqlite3.connect(self.folder / "journal.sqlite")
        self.log.execute("PRAGMA locking_mode=EXCLUSIVE")  # A second copy of this match can't start.
        self.log.executescript(JOURNAL)
        saved = self.log.execute("SELECT room, build, seed, first FROM saved_match").fetchone()
        # FIRST is the turn the match began on. A later starting era begins on a later turn.
        self.room, self.saved_build, self.seed, self.first = saved or (
            uuid4().hex, None, (self.folder / "Opening.Civ5Save").read_bytes(), None)
        self.rules = MatchRules(self, settings)

    # The game core and the journal

    def start(self):
        """Start the game core from the opening or the last checkpoint."""
        run = self.folder / "core"
        shutil.rmtree(run, ignore_errors=True)
        run.mkdir()
        checkpoint = self.log.execute("SELECT sequence, turn, build, save FROM checkpoint").fetchone()
        save = run / "start.Civ5Save"
        save.write_bytes(checkpoint[3] if checkpoint else self.seed)
        self.game = self.resources.enter_context(self.launch(run, "loadgame", save, settings=dict(
            MATCH_NETWORK_GAME="1", MATCH_SEAT="server", MATCH_ROOM=self.room)))
        state = self.game.send("state")
        self.turn, self.build = state["turn"], state["build"]
        if self.saved_build not in (None, self.build):
            raise RuntimeError("Restore the build that this match was started with")
        if checkpoint and checkpoint[1:3] != (self.turn, self.build):
            raise RuntimeError("The checkpoint belongs to a different turn or build")
        self.sequence = checkpoint[0] if checkpoint else 0
        alive = self.game.send("match view alive")
        self.seats = len(alive)
        # A checkpoint includes defeated players. Keep when each one lost.
        self.lost = dict(self.log.execute("SELECT seat, sequence FROM elimination WHERE sequence <= ?", (self.sequence,)))
        self.living = set(range(self.seats)) - self.lost.keys()
        if self.living != {i for i in range(self.seats) if alive[i]}:
            raise RuntimeError("The saved match and journal disagree on player elimination")
        self.completed, self.verified = set(), set()  # Seats that ended the turn, and those whose games agree
        self.arrivals = {}  # Where continued routes ended this turn
        self.ready_at, self.open_at, self.held = {}, None, None

    def recover(self):
        """Repeat the journal, so the game core is where it was before a restart."""
        with self.log:
            # A click may already be waiting for a decision that was never made.
            self.log.execute("INSERT INTO orders SELECT sequence, turn, 'match cancel', 0, NULL, NULL, NULL FROM pending_window")
            self.log.execute("DELETE FROM pending_window")
        started = ms()
        self.start()
        if self.saved_build is None:
            self.first = self.turn
            with self.log:
                self.log.execute("INSERT INTO saved_match VALUES (?, ?, ?, ?)", (self.room, self.build, self.seed, self.first))
        rows = self.history(self.sequence)
        if self.sequence or rows:
            self.recovery = dict(turn=self.turn, sequence=self.sequence, replayed=len(rows))
        for row in rows:
            if row["advance"]:
                self.result = self.game.next_turn(row["command"], row["turn"])
                if not self.result:
                    self.check_elimination(row["sequence"])
            elif row["command"] != "match cancel":
                try:
                    if self.carry_out(row["command"]) is False:
                        raise RuntimeError("refused")
                except RuntimeError as error:
                    if self.game.p.poll() is not None:
                        raise
                    # Go on without it rather than lose the match. A player's
                    # game that differs afterwards has to load the match again.
                    print(f"Order {row['sequence']} could not be repeated, {row['command']}: {error}", flush=True)
            self.progress(row)
        # Only the request survives. Every game must report its state again.
        held = self.log.execute("SELECT seat FROM pending_completion WHERE turn=?", (self.turn,)).fetchone()
        if held:
            self.held = held[0]
        if self.recovery:
            self.recovery["elapsed_ms"] = ms() - started
            print(f"Recovered to turn {self.turn} from {self.recovery}", flush=True)
        self.refuse_failed()

    def refuse_failed(self):
        # The same order for the rest of its turn, and for good once it has failed again.
        self.refused = {command for command, in self.log.execute(
            "SELECT command FROM failed_order GROUP BY command HAVING MAX(turn) = ? OR COUNT(*) > 1", (self.turn,))}

    def history(self, sequence):
        """The journal after this order, as the players receive it."""
        result = []
        for number, turn, command, advance, seed, targets, waiting in self.log.execute(
                "SELECT * FROM orders WHERE sequence > ? ORDER BY sequence", (sequence,)):
            entry = dict(sequence=number, turn=turn, command=command, advance=bool(advance), room=self.room)
            if seed is not None:
                entry["before"] = seed
            if targets is not None:
                entry["targets"] = json.loads(targets)
            if waiting is not None:
                entry["waiting"] = json.loads(waiting)
            if lost := self.lost_at(number):
                entry["eliminated"] = lost
            if self.result and number == self.sequence:
                entry["result"] = self.result
            result.append(entry)
        return result

    def carry_out(self, command):
        """Give the game core one order that does not end the turn, live or from the journal, and let it settle.
        Return its answer, or False if Civ V's rules don't allow the order."""
        answer = self.game.send(command)
        if answer is False:
            return False
        action = command.split(" ", 2)[1]
        if action in MOVES or orders.hands_over_city(command):
            self.result = self.settle_movement()
            return answer
        # The game removes a used unit at the end of this update.
        state = self.game.send("match state") if action in SETTLE else answer
        self.result = answer.get("result") or state.get("result")
        if not self.result and not self.game.human_phase(state, self.turn):
            raise RuntimeError(f"Unexpected phase at {command}: {state}")
        return answer

    def settle_movement(self):
        # The game core only updates on request. A move over several tiles can
        # leave a mission timer running after the unit reaches its goal.
        for _ in range(2000):
            state = self.game.send("match state")
            if state.get("result") or not self.game.send("match view units busy"):
                if not state.get("result") and not all(state["active"][i] for i in self.living):
                    self.check_elimination(self.sequence + 1)
                return state.get("result")
        raise RuntimeError(f"Unit movement stalled on turn {self.turn}")

    def check_elimination(self, sequence):
        # A disconnected player still counts. Only the game core can close a seat.
        alive = self.game.send("match view alive")
        if any(alive):
            for seat in [i for i in self.living if not alive[i]]:
                self.lost[seat] = sequence
                self.living.remove(seat)

    def lost_at(self, sequence):
        return sorted(seat for seat, at in self.lost.items() if at == sequence)

    def record(self, command, started, *, advance=False, following=False, before=None, targets=None, waiting=None,
               apply_at=None, stand_in=None):
        """Write a decision to the journal, then send it to everyone. FOLLOWING announces another decision right after it."""
        update = dict(sequence=self.sequence + 1, command=command, turn=self.turn, advance=advance, room=self.room)
        update.update({name: value for name, value in dict(targets=targets, waiting=waiting, result=self.result).items() if value})
        if before is not None:
            update["before"] = before
        if advance and not self.result:
            self.check_elimination(update["sequence"])
        if lost := self.lost_at(update["sequence"]):
            update["eliminated"] = lost
        checkpoint = advance and not self.result and (self.turn + 1) % CHECKPOINT == 0
        data = self.game.send("save").read_bytes() if checkpoint else None
        with self.log as log:
            log.execute("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (update["sequence"], self.turn, command, advance, before,
                         json.dumps(targets) if targets else None, json.dumps(waiting) if waiting else None))
            if stand_in is not None:
                log.execute("INSERT INTO stand_in VALUES (?, ?)", (update["sequence"], stand_in))
            log.executemany("INSERT INTO elimination VALUES (?, ?)", [(update["sequence"], i) for i in lost])
            log.execute("DELETE FROM pending_window WHERE sequence=?", (update["sequence"],))
            if following:
                # A later click is already held by another game. A restart
                # must close that hold even if it interrupts the next window.
                log.execute("INSERT INTO pending_window VALUES (?, ?)", (update["sequence"] + 1, self.turn))
            if advance and self.held is not None:
                log.execute("DELETE FROM pending_completion WHERE turn=?", (self.turn,))
            if checkpoint:
                log.execute("DELETE FROM checkpoint")
                log.execute("INSERT INTO checkpoint VALUES (?, ?, ?, ?)",
                            (update["sequence"], self.turn + 1, self.build, data))
        self.deciding = None
        self.progress(update)
        update["elapsed_ms"] = ms() - started
        if apply_at is not None:
            update["applyAt"] = apply_at
        for seat in self.joined:
            if seat in self.living or seat in lost:
                send(self.clients[seat], update)
                if self.held is not None and lost and seat in self.living:
                    send(self.clients[seat], dict(held=True, sequence=self.sequence, turn=self.turn))

    def progress(self, entry):
        """What a decision changes about the match, both live and from the journal."""
        self.sequence = entry["sequence"]
        self.verified.clear()
        words = entry["command"].split()
        if entry["advance"]:
            self.turn += 1
            self.completed.clear()
            self.arrivals.clear()
            self.ready_at.clear()
            self.held = self.open_at = None
            if self.refused:
                self.refuse_failed()
            self.rules.advanced()
        elif self.lost_at(self.sequence) and self.living <= self.completed:
            # The last attacker may die after everyone else ended their turn.
            self.held = min(self.living)
        elif words[1] == "resume":
            # The journal names the next goal. The unit can stop short of it or
            # go on to a queued leg. Note where it actually stopped.
            owner, uid, _, y = map(int, words[3:7])
            if y >= 0:  # A resumed excavation carries a build ID and -1.
                for unit in self.game.send(f"match view {owner}")["player"]["units"]:
                    if unit["id"] == uid and unit["owner"] == owner and not unit.get("busy") and unit["moves"] <= 0:
                        self.arrivals[self.sequence] = (unit["type"], unit["x"], unit["y"], unit["moves"])
                        break
        elif words[1] == "complete":
            self.completed.add(int(words[2]))
        elif words[1] == "reopen":
            self.completed.discard(int(words[2]))

    def check_core(self):
        if self.game and self.game.p.poll() is not None:
            # Drop every connection. match.py starts again from the journal.
            print(f"Game core {self.game.p.pid} exited with {self.game.p.returncode}", flush=True)
            self.undo("the game core stopped")
            os._exit(70)

    def undo(self, error):
        """The game core may have stopped halfway through an order, or can't record what it did.
        Start it again from the journal, without that order, and refuse the order from then on."""
        if not self.deciding:
            return
        print(f"Undone on turn {self.turn}: {', '.join(self.deciding)}: {error}", flush=True)
        try:
            with self.log:
                self.log.executemany("INSERT INTO failed_order VALUES (?, ?)", [(self.turn, c) for c in self.deciding])
        except sqlite3.Error as problem:
            print(f"Could not note it: {problem}", flush=True)
        self.game.p.kill()
        self.game.p.wait()
        os._exit(70)

    def watch_core(self):
        self.check_core()
        asyncio.get_running_loop().call_later(1, self.watch_core)

    # Comparing each player's game with the server's

    def compare(self, seat, request):
        if request["sequence"] != self.sequence:
            return dict(stale=True)
        actual, expected = request["observed"], self.game.send(f"match view {seat}")
        self.note_whole(seat, actual.pop("whole", None), expected.pop("whole", None))
        if actual == expected:
            return dict(matched=True)
        reply = dict(room=self.room, sequence=self.sequence)
        if dict(actual, seed=expected["seed"]) == expected:
            # Only a single extra draw is covered. Never replace the random
            # numbers when anything else differs.
            if actual.get("seed") == next_seed(expected["seed"]):
                return dict(reply, random=[self.turn, actual["seed"], expected["seed"]])
            changes = None
        else:
            changes = local_differences(seat, self.turn, actual, expected, self.log, self.arrivals)
        if not changes:
            self.note_gaps(seat, expected, actual)
            return dict(unhandled=True)
        # Each correction is followed by a fresh full report, so none is ever
        # written over a newer state.
        field, target = changes[0]
        reply[field] = target
        if len(changes) > 1:
            reply["remaining"] = len(changes) - 1
        return reply

    def note_whole(self, seat, seen, own):
        """Log it when a player's copy leaves the server's game, even where that player's view looks the same."""
        if seen is None or own is None:
            return
        parts = [name for name, a, b in zip(("map", "units", "cities", "players"), seen, own) if a != b]
        if parts != self.apart.get(seat, []):
            self.apart[seat] = parts
            found = "differs from the server in: " + ", ".join(parts) if parts else "agrees with the server again"
            print(f"Seat {seat}'s whole game {found} (turn {self.turn}, order {self.sequence})", flush=True)

    def note_gaps(self, seat, expected, actual):
        """Keep what differs, so the cause can be repaired later."""
        found = f"{gaps(expected, actual)[:4]}"[:600]
        if self.strange.get(seat) != found:
            self.strange[seat] = found
            print(f"Seat {seat} differs on turn {self.turn} after {self.sequence}: {found}", flush=True)

    def rescue(self, seat, sequence, cause):
        """A player's game can't go on: it refused a confirmed order or stays different.
        Have it load the server's state, but not again and again."""
        entry = next((entry["command"] for entry in self.history(sequence)), None) if sequence < self.sequence else None
        now = ms()
        recent = [at for at in self.rescues.get(seat, ()) if now - at < RESCUE_TIME] + [now]
        stuck = len(recent) > RESCUES
        # After that the player can still try again themselves.
        self.rescues[seat] = [] if stuck else recent
        print(f"Seat {seat} can't go on, turn {self.turn}, decision {sequence} of {self.sequence}, {str(cause)[:200]}, "
              f"next {entry}, differs {self.strange.pop(seat, None)}, {'left out' if stuck else 'loads again'}", flush=True)
        self.rules.notice("stuck" if stuck else "rescue", seat)
        return dict(over=dict(reason="stuck")) if stuck else dict(reload=True)

    # Orders

    def reject(self, seat, **more):
        """The player sees that this order was declined."""
        if seat in self.clients:
            send(self.clients[seat], dict(rejected=True, room=self.room, turn=self.turn, sequence=self.sequence, **more))

    def refuse_late(self, seat, action):
        """This order belongs to an earlier state. The player's game drops it without a word."""
        reply = dict(stale=True, room=self.room, turn=self.turn, sequence=self.sequence)
        if action == "complete":
            reply["ending"] = True  # An order may follow End Turn, so say which one this answers.
        if seat in self.clients:
            send(self.clients[seat], reply)

    def opening(self, now):
        """Whether this turn still waits for its shared start."""
        return bool(self.ready_at) and (self.open_at is None or now < self.open_at)

    def take_back(self, seat, turn):
        """As in Civ V, any order after End Turn takes it back while someone else is still playing."""
        rules = self.rules
        if (self.result or turn != self.turn or seat not in self.living & self.completed
                or self.held is not None or self.living <= self.completed or self.opening(ms())
                or rules.halted or rules.over or rules.expired or rules.stands_in(seat)
                or rules.regents and rules.regents[seat]):
            return False
        started, command = ms(), f"match reopen {seat}"
        self.deciding = [command]
        if self.carry_out(command) is False:
            raise RuntimeError(f"Refused {command}")
        # A window which another player opened keeps its deadline and its clicks, behind this order.
        self.record(command, started, following=self.window is not None)
        if self.window is not None:
            self.window["sequence"] = self.sequence + 1
        return True

    async def contest(self, seat, request, now):
        """Another player may want the same tile, belief or project. Decide at the end of the click's time window."""
        stamp = request.get("stamp")
        valid = (orders.contested(request) and type(stamp) in (int, float) and stamp <= now
                 and not (self.ready_at and (self.open_at is None or stamp < self.open_at)))
        if valid:
            request = dict(request, stamp=admit(stamp, now))
        if not valid or now > midpoint(request["stamp"]) + HALF:
            self.reject(seat)
            return
        center = int(midpoint(request["stamp"]))
        entries = self.contested.setdefault(center, {})
        entries[seat] = (now, request)
        while (remaining := center + HALF - ms()) > 0:
            await asyncio.sleep(remaining / 1000)
        while self.window is not None:
            await self.window_closed(now)
        # The first one here resolves every choice, one after the other.
        if self.contested.pop(center, None) is None:
            return
        priority = order([(at, i, data["stamp"]) for i, (at, data) in entries.items()], Random())
        if len(priority) > 1:
            print("Shared", request["action"], "window", center, "priority", [i for i, _ in priority], flush=True)
        for i, _ in priority:
            # Someone may have left since. The others still get their answer.
            if i in self.clients:
                self.order(i, entries[i][1], apply_at=center + TARGET)
            if self.result:
                break

    def order(self, seat, request, *, apply_at=None):
        """Decide one order of a player, or of the server for an absent player."""
        if self.result:
            if seat in self.clients:
                send(self.clients[seat], dict(result=self.result, sequence=self.sequence))
            return
        action = request["action"]
        if (action == "reopen" or request["turn"] != self.turn or seat not in self.living or seat in self.completed
                or self.window is not None or self.opening(ms()) or self.held is not None and action != "complete"):
            self.refuse_late(seat, action)
        elif action == "complete":
            self.complete(seat, request.get("force") is True)
        else:
            self.choose(seat, request, apply_at)

    def choose(self, seat, request, apply_at):
        action = request["action"]
        command = (orders.resume(self.turn, seat, request.get("order")) if action == "resume" else orders.write(seat, request))
        more = dict(rejected_city=request.get("city")) if action == "produce" else {}
        if command is None or not orders.rival(seat, request, self.living, self.seats) or command in self.refused:
            self.reject(seat, **more)
            return
        started = ms()
        self.deciding = [command]
        answer = self.carry_out(command)
        if answer is False:
            self.deciding = None
            if action in RETRIED:
                self.refuse_late(seat, action)
            else:
                self.reject(seat, **more)
            return
        self.record(command, started, before=answer.get("before"), apply_at=apply_at,
                    stand_in=seat if self.rules.stands_in(seat) else None)

    def complete(self, seat, force):
        """End Turn. The last one first makes sure that every game agrees with the server."""
        # Once time is up, open choices wait for the next turn.
        if not (self.rules.expired or self.rules.stands_in(seat)) and not self.game.send(
                f"match view can end {seat}{' force' * force}"):
            self.refuse_late(seat, "complete")
            return
        command, started = f"match complete {seat}", ms()
        if self.living <= self.completed | {seat}:
            if self.held is None or not self.watched() <= self.verified:
                held = dict(held=True, sequence=self.sequence, turn=self.turn)
                if self.held is None:
                    with self.log:
                        self.log.execute("INSERT INTO pending_completion VALUES (?, ?)", (self.turn, seat))
                    self.held = seat
                    # An earlier report can predate the last click. Ask every game again.
                    self.verified.clear()
                    for observer in self.joined & self.living:
                        send(self.clients[observer], held)
                elif seat in self.clients:
                    send(self.clients[seat], held)
                return
            self.advance(command, started, seat)
            return
        self.deciding = [command]
        if self.carry_out(command) is False:
            raise RuntimeError(f"Refused {command}")
        self.record(command, started, stand_in=seat if self.rules.stands_in(seat) else None)

    def advance(self, command, started, seat):
        self.deciding = [command]
        self.result = self.game.next_turn(command, self.turn)
        self.record(command, started, advance=True, stand_in=seat if self.rules.stands_in(seat) else None)

    def resume_for(self, seat, route):
        """Continue one of an absent player's queued routes. Return True unless the game core refuses it."""
        command = "match resume " + route
        if command in self.refused:
            return False
        started = ms()
        self.deciding = [command]
        if self.carry_out(command) is False:
            self.deciding = None
            return False
        self.record(command, started, stand_in=seat)
        return True

    def regent(self, seat, kind):
        """From the next turn on, Civ V plays this seat or its player does."""
        started, command = ms(), f"match regent {seat} {kind}"
        self.deciding = [command]
        if self.carry_out(command) is False:
            raise RuntimeError(f"Refused {command}")
        self.record(command, started)

    # The start and end of a turn

    def watched(self):
        """Living seats whose games must agree before a turn opens or closes."""
        return self.living & self.rules.present()

    def ready(self, seat, request, now):
        # This game has finished the computer players' turn and agrees with the
        # server. A slow one must not give the others a head start.
        if (request["turn"] != self.turn or request["sequence"] != self.sequence
                or seat not in self.living or seat not in self.verified or not self.selecting() or self.window is not None):
            send(self.clients[seat], dict(stale=True))
            return
        self.ready_at[seat] = now
        if self.open_at is None:
            self.try_open(now)
        else:
            # A reconnect or a repeated message cannot move an announced opening.
            self.announce_opening([seat])

    def try_open(self, now=None):
        # The first turn waits for everyone. A later one opens without a player who has left.
        needed = self.living if self.turn == self.first else self.watched()
        if self.open_at is not None or not self.ready_at or not needed <= self.ready_at.keys() | self.completed:
            return
        # Leave time for the message, and open in the middle of a window.
        self.open_at = midpoint((ms() if now is None else now) + HALF + WINDOW / 2)
        self.announce_opening(self.ready_at)
        self.rules.opened()

    def announce_opening(self, audience):
        for i in audience:
            send(self.clients[i], dict(turn=self.turn, sequence=self.sequence, arrived=self.ready_at[i], opens=self.open_at))

    def resume_opening(self, seat, turn):
        # A restart forgets the shared start, but a game that already has it
        # never says ready again. Do not leave a returning player waiting.
        if self.open_at is None and turn == self.turn and seat in self.living:
            self.open_at = ms()
            self.announce_opening(self.ready_at)
            self.rules.opened()

    def release_held(self):
        needed = self.watched()
        if self.held is None or not needed or not needed <= self.verified:
            return
        if self.held in self.completed:
            # The last player who was still acting has just lost. Everyone else had ended the turn.
            self.advance("match advance", ms(), self.held)
        else:
            # Nothing changed since this End Turn was accepted, by button or by force.
            self.order(self.held, dict(turn=self.turn, action="complete", force=True))

    # Moves and attacks

    def selecting(self):
        return self.game is not None and not self.result and self.held is None

    def follows_steps(self, seat, sequence, stamp):
        """Whether only other players' earlier actions stand between this click and the current state."""
        if not self.selecting() or stamp is None or sequence is None or not 1 <= sequence <= self.sequence:
            return False
        center = midpoint(stamp)
        for entry in self.history(sequence - 1):
            words = entry["command"].split()
            if entry["turn"] != self.turn:
                return False
            if words[1] == "steps":
                if int(words[2]) >= center or str(seat) in words[3::11]:
                    return False
            elif words[1] in ("cancel", "advance"):
                return False
            # A retry must never carry our own accepted order forward. But this
            # click may have taken back an End Turn which was still on its way.
            elif int(words[3] if words[1] == "resume" else words[2]) == seat and words[1] not in ("complete", "reopen", "regent"):
                return False
        return True

    def open_window(self):
        """Reserve the next decision for the clicks of one time window. The first click sets its clock."""
        sequence = self.sequence + 1
        with self.log:
            self.log.execute("INSERT INTO pending_window VALUES (?, ?)", (sequence, self.turn))
        self.window = dict(sequence=sequence, center=None, arrivals=[], orders={}, closed=asyncio.Event())

    def schedule(self, center):
        if self.window["center"] is not None:
            self.timer.cancel()
        self.window["center"] = center
        self.timer = asyncio.get_running_loop().call_later((center + HALF - ms()) / 1000, self.resolve)

    def submit(self, seat, request, now):
        """Accept one move or attack into its time window. A repeated message counts once."""
        if self.result or seat not in self.living:
            return
        if seat in self.completed or self.held is not None:
            # The turn is closing. The game still holds this click and needs an answer.
            self.reject(seat)
            return
        stamp, sequence, mission = request["stamp"], request["sequence"], request["order"]
        if self.follows_steps(seat, sequence, stamp):
            sequence = self.sequence + 1
        if self.window is None and self.selecting() and sequence == self.sequence + 1:
            self.open_window()
        w = self.window
        if w is None or sequence != w["sequence"] or seat in w["orders"]:
            return
        # The game core decides later whether the unit can go there.
        valid = (len(mission) == 8 and mission[1] == seat and all(type(n) is int and abs(n) <= orders.BIGGEST for n in mission)
                 # A click held back by a pause still needs its reply.
                 and not (self.rules.halted and not w["arrivals"])
                 and self.selected(mission) not in self.refused
                 and stamp <= now and not (self.ready_at and (self.open_at is None or stamp < self.open_at)))
        if not valid:
            # Even a lone invalid click needs an answer. A valid one can still replace this deadline.
            if w["center"] is None:
                w["cancel"] = True
                self.schedule(midpoint(now))
            return
        stamp = admit(stamp, now)
        center = midpoint(stamp)
        if not w["arrivals"] or center < w["center"]:
            self.schedule(center)
        w["orders"][seat] = mission
        w["arrivals"].append((now, seat, stamp))

    @staticmethod
    def selected(mission):
        return "move " + " ".join(map(str, mission))

    def resolve(self):
        """The window's time is up. Carry out its first action, then the next ones right after it."""
        started, w = ms(), self.window
        # Some event loops run timers up to a clock tick early.
        if (remaining := w["center"] + HALF - started) > 0:
            self.timer = asyncio.get_running_loop().call_later(remaining / 1000, self.resolve)
            return
        self.window = None
        try:
            priority = [seat for seat, center in order(w["arrivals"], Random()) if center == w["center"]]
            if not w["arrivals"] and w.get("cancel"):
                self.record("match cancel", started)
                return
            if len(priority) > 1:
                print("Shared window", int(w["center"]), "arrivals",
                      [round(at - w["center"], 2) for at, _, _ in w["arrivals"]], "priority", priority, flush=True)
            # A step can move the next player's unit, free its way or change
            # its cost. So each decision settles a single step.
            first, rest = priority[:1], priority[1:]
            self.deciding = [self.selected(w["orders"][seat]) for seat in first]
            words = [str(n) for seat in first for n in w["orders"][seat]]
            judged = self.game.send(" ".join(["match judge", str(w["sequence"]), *words]))
            self.result = self.settle_movement()
            later = [] if self.result else [item for item in w["arrivals"] if item[1] in self.living and
                                            (item[1] in rest or midpoint(item[2]) > w["center"])]
            steps = [str(n) for step in judged["accepted"] for n in step]
            self.record(" ".join(["match steps", str(int(w["center"])), *steps]), started, following=bool(later),
                        waiting=sorted(i for _, i, _ in later), apply_at=int(w["center"]) + TARGET,
                        before=judged["before"] if steps else None,
                        targets=judged["targets"] if any(t[1] for t in judged["targets"]) else None)
            if later:
                self.window = dict(sequence=self.sequence + 1, center=None, arrivals=later, closed=asyncio.Event(),
                                   orders={i: w["orders"][i] for _, i, _ in later})
                self.schedule(min(midpoint(stamp) for _, _, stamp in later))
        except Exception as error:
            self.check_core()
            self.undo(error)
            for stream in self.clients.values():
                send(stream, dict(error=str(error)))
        finally:
            w["closed"].set()

    async def window_closed(self, now):
        """Wait for the decision that is being made. A click that never arrived gets a "match cancel"."""
        if self.window is None:
            self.open_window()
        w = self.window
        if w["center"] is None:
            w["cancel"] = True
            self.schedule(midpoint(now))
        await w["closed"].wait()

    # Connections

    def chat(self, seat, text, to):
        # The sender is the authenticated seat. Chat has no journal entry, so a
        # rejoining game sees no old messages.
        if isinstance(text, str):
            # A Chinese keyboard types wide spaces.
            text = "".join(c for c in " ".join(text.split()) if c.isprintable())
        if (seat not in self.joined or not isinstance(text, str) or not 0 < len(text) <= 255
                or type(to) is not int or not EVERYONE <= to < self.seats or to == seat):
            send(self.clients[seat], dict(sender=-1, chat=""))
        # A command goes to the server alone, whoever the line was meant for.
        elif self.rules.say(seat, text):
            pass
        elif to != EVERYONE and to not in self.joined:
            self.rules.notice("gone", to, seats=[seat])
        else:
            for i in list(self.joined) if to == EVERYONE else [seat, to]:
                send(self.clients[i], dict(sender=seat, chat=text, to=to))

    def enter(self, seat, build):
        """A new copy of the game loads the match as it is now."""
        if self.result or self.rules.over:
            return dict(incompatible=True, result=self.result or dict(team=-1, victory=-1))
        if seat not in self.living:
            return dict(incompatible=True, eliminated=True)
        if seat in self.joined or build != self.build:
            return dict(incompatible=True)
        state = self.game.send("seat save")
        if state["turn"] != self.turn:
            raise RuntimeError("The game advanced while a player entered")
        data = (self.game.run / "saves/Client.Civ5Save").read_bytes()
        # An End Turn that is still held shows every other player's turn as ended.
        held = self.held == seat and seat not in self.completed
        closed = set(range(self.seats)) - {seat} if held else self.completed & self.living
        self.rules.loads(seat)
        return dict(room=self.room, build=self.build, sequence=self.sequence, turn=self.turn, seats=self.seats,
                    completed=sum(1 << i for i in closed), held=held, seed=state["seed"], names=self.names,
                    save=b64encode(data).decode("ascii"))

    async def catch_up(self, seat, stream, request, now):
        """A game joins, or comes back after an interruption."""
        if request["room"] != self.room or request["build"] != self.build:
            send(stream, dict(incompatible=True))
            return
        if self.rules.replaced(seat, request["sequence"]):
            # The server finished a turn for this player. Their running game needs a new copy of the match.
            send(stream, dict(reload=True))
            return
        if request["sequence"] == self.sequence and request.get("selection") == self.sequence + 1 and self.selecting():
            await self.window_closed(now)
        while self.follows_steps(seat, request.get("selection"), request.get("stamp")):
            await self.window_closed(now)
        self.joined.add(seat)
        send(stream, dict(turn=self.turn, room=self.room, build=self.build, sequence=self.sequence, recovery=self.recovery,
                          held=self.held == seat, barrier=self.held is not None, orders=self.history(request["sequence"])))
        self.resume_opening(seat, request.get("opened"))
        if (seat in self.completed and self.held is None and self.open_at is not None and request.get("opened") != self.turn):
            # A new copy of the game whose player had ended the turn. They can still go on with it.
            self.ready_at.setdefault(seat, now)
            self.announce_opening([seat])
        self.publish_roster()
        self.rules.joined(seat)

    def report(self, seat, stream, request):
        if request.get("sample"):
            # A sample during the turn may race a later order. It never closes or opens a turn.
            result = self.compare(seat, request) if self.held is None else dict(stale=True)
            send(stream, dict(result, sample=request["sample"]))
            return
        comparison = self.compare(seat, request)
        send(stream, comparison)
        if self.sequence == request["sequence"]:
            if not comparison.get("matched"):
                self.verified.discard(seat)
            elif self.held is None or request.get("barrier"):
                self.verified.add(seat)
            # The answer comes before the new turn on this connection.
            self.release_held()

    def answered(self, seat, now):
        """Measure a player's connection by the presence update they answer."""
        if self.asked.get(seat):
            asked, busy = self.asked[seat].pop(0)
            # Nobody's answer is read while the game core works.
            if self.game.busy - busy < 20:
                self.pings[seat] = now - asked

    def publish_roster(self):
        """Tell everyone who is here, every three seconds."""
        if self.pulse:
            self.pulse.cancel()
            self.pulse = None
        if not self.joined:
            return
        now, busy = ms(), self.game.busy
        roster = [sum(1 << i for i in seats) for seats in (self.clients, self.joined)]
        # An update without an answer already shows how long its player has been out of reach.
        slow = {seat: now - asked[0][0] - busy + asked[0][1] for seat, asked in self.asked.items() if asked}
        pings = [round(max(self.pings[i], slow.get(i, 0))) if i in self.pings else -1 for i in range(self.seats)]
        for seat in self.joined:
            send(self.clients[seat], dict(roster=roster))
        self.rules.notice("ping", *pings)
        for seat in self.joined:
            self.asked.setdefault(seat, []).append((now, busy))
        self.pulse = asyncio.get_running_loop().call_later(3, self.publish_roster)

    async def handle(self, seat, stream, request, now):
        op = request["op"]
        if op == "time":
            send(stream, dict(time=now, seat=seat))
        elif op == "enter":
            while self.window is not None:
                await self.window_closed(now)
            send(stream, self.enter(seat, request["build"]))
        elif op == "catchup":
            await self.catch_up(seat, stream, request, now)
        elif seat not in self.joined:
            send(stream, dict(incompatible=True))
        elif op == "pulse":
            self.answered(seat, now)
            send(stream, dict(clock=now, sent=request["sent"]))
        elif op == "chat":
            self.chat(seat, request.get("text"), request.get("to", EVERYONE))
        elif op == "report":
            self.report(seat, stream, request)
        elif op == "ready":
            self.ready(seat, request, now)
        elif op == "rescue":
            send(stream, self.rescue(seat, int(request["sequence"]), request.get("cause")))
        elif op == "submit":
            if seat in self.completed:
                self.take_back(seat, request["order"][0])
            self.submit(seat, request, now)
        elif op == "order" and request["action"] in orders.ACTIONS:
            action = request["action"]
            if seat in self.completed and action not in orders.OWN_STEPS:
                if self.take_back(seat, request["turn"]) and action == "reopen":
                    return
            if self.rules.halted or self.rules.over:
                # The game blocks new input too. This order was already on its way.
                self.refuse_late(seat, action)
            elif action in orders.CONTESTED:
                await self.contest(seat, request, now)
            else:
                # Another player's move can come first. Check this order on the board after it.
                while self.window is not None:
                    await self.window_closed(now)
                self.order(seat, request)
        else:
            send(stream, dict(denied=True))

    async def connect(self, seat, reader, stream):
        """Serve one player's connection until it ends."""
        if seat in self.clients:
            stream.close()
            return
        self.clients[seat] = stream
        try:
            self.publish_roster()
            while True:
                # A game that has joined answers the presence update every three seconds. A
                # broken route may never report its end, so give up after five missed ones.
                line = await asyncio.wait_for(reader.readline(), 15 if seat in self.joined else None)
                if not line:
                    break
                now = ms()
                await self.handle(seat, stream, json.loads(line), now)
                await stream.drain()
        except (asyncio.TimeoutError, ConnectionError):
            pass
        except Exception as error:
            print(f"Seat {seat}'s connection failed: {error!r}", flush=True)
            self.check_core()
            self.undo(error)
            send(stream, dict(error=str(error)))
        finally:
            self.rules.disconnected(seat, seat in self.joined)
            for seats_here in (self.joined, self.verified):
                seats_here.discard(seat)
            for by_seat in (self.ready_at, self.asked, self.pings, self.clients):
                by_seat.pop(seat, None)
            stream.close()
            self.publish_roster()


async def main(folder):
    settings = json.loads((folder / "match.json").read_text(encoding="utf-8"))
    match = Match(folder, settings)
    try:
        await serve(match, folder, settings)
    finally:
        match.game = None  # Its exit is expected now.
        with suppress(RuntimeError):  # Ctrl+C has stopped the game core too.
            match.resources.close()


async def serve(match, folder, settings):
    match.recover()
    match.watch_core()
    match.rules.start()
    server = await seats.listen(match, folder, settings)
    print(f"Turn {match.turn} is ready for {match.seats} players on port {settings['port']}", flush=True)
    await match.rules.done.wait()
    server.close()
    await asyncio.sleep(1)  # Let the last messages leave.


if __name__ == "__main__":
    try:
        asyncio.run(main(Path(sys.argv[1]).resolve(strict=True)))
    except KeyboardInterrupt:
        sys.exit(130)
