# Copyright (c) 2026 Alan Wang
"""A stand-in for the game core, so the server's logic can be tested without Civ V."""
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import coordinator  # noqa: E402
from coordinator import Match, ms  # noqa: E402

SETTINGS = dict(timer=0, wait=120, remakeBefore=20)


class Core:
    """Answers like server/lua/match.lua. Every move succeeds, so only the order of things matters."""
    busy = 0
    broken = "?"  # It fails halfway through orders with this text.

    def __init__(self, seats, turn=0):
        self.alive, self.turn, self.orders = [True] * seats, turn, []
        self.p = type("Process", (), dict(pid=1, returncode=None, poll=lambda self: None,
                                          kill=lambda self: None, wait=lambda self: None))()
        self.view = dict(gold=5)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def human_phase(self, state, turn):
        return state["turn"] == turn

    def next_turn(self, command, turn):
        assert turn == self.turn
        self.order(command)
        self.turn += 1

    def order(self, command):
        if self.broken in command:
            raise RuntimeError("ERROR test")
        if command.startswith("match reopen "):
            # The real one refuses this for a seat that has not finished.
            done = [c for c in self.orders if c.split()[1] in ("complete", "reopen") and c.split()[2] == command.split()[2]]
            assert done and done[-1].startswith("match complete "), (command, self.orders)
        self.orders.append(command)

    def send(self, text):
        words = text.split()
        if text == "state":
            return dict(turn=self.turn, build="build", net=True)
        if text == "match state":
            return dict(turn=self.turn, active=list(self.alive))
        if words[:2] == ["match", "view"]:
            if words[2].isdigit():
                return dict(self.view, player=dict(units=[]))
            return dict(alive=list(self.alive), regents=[0] * len(self.alive), units=False, can=True,
                        delegated=False, routes=[], clock=40)[words[2]]
        if words[:2] == ["match", "judge"]:
            if self.broken in text:
                raise RuntimeError("ERROR test")
            orders = [list(map(int, words[i:i+8])) for i in range(3, len(words), 8)]
            assert len(orders) <= 1, "Another order can change what this one does"
            rows = [[*order[1:6], order[4], order[5], 60, order[4] + 1, order[5], 120] for order in orders]
            return dict(before=7, accepted=rows, targets=[[-1, 0, 0]] * len(rows))
        self.order(text)
        return dict(turn=self.turn, active=list(self.alive))


class Stream:
    def __init__(self):
        self.lines, self.closed = [], False
        self.transport = self

    def write(self, data):
        self.lines.append(json.loads(data))

    async def drain(self):
        pass

    def close(self):
        self.closed = True

    abort = close


def start(folder, seats=2, *, core=None, **settings):
    """A match that has read its journal, with nobody connected."""
    (folder / "Opening.Civ5Save").write_bytes(b"save")
    core = core or Core(seats)
    match = Match(folder, dict(SETTINGS, players=[dict(name=f"P{i}") for i in range(seats)], **settings), lambda *_, **__: core)
    match.recover()
    return match, core


class Table:
    """Every seat talks to the server through its own connection, as the client does."""

    def __init__(self, folder, seats=2, **more):
        self.match, self.core = start(folder, seats, **more)
        self.readers, self.streams, self.tasks = [], [], []
        for seat in range(seats):
            self.connect(seat)

    def connect(self, seat):
        reader, stream = asyncio.StreamReader(), Stream()
        self.tasks.append(asyncio.ensure_future(self.match.connect(seat, reader, stream)))
        self.readers[seat:seat+1], self.streams[seat:seat+1] = [reader], [stream]

    async def ready(self):
        await asyncio.sleep(0)
        self.match.joined = set(range(len(self.streams)))
        self.match.rules.regents = [0] * len(self.streams)
        return self

    def lines(self, seat):
        """What this player received, without the regular presence updates."""
        return [line for line in self.streams[seat].lines if "roster" not in line and not str(line.get("chat")).startswith("ping|")]

    async def ask(self, seat, wait=.02, **request):
        self.readers[seat].feed_data(json.dumps(request).encode() + b"\n")
        if wait:
            await asyncio.sleep(wait)
        lines = self.lines(seat)
        return lines[-1] if lines else None

    def end(self, seat):
        return self.ask(seat, op="order", turn=self.match.turn, action="complete")

    def skip(self, seat, **more):
        return self.ask(seat, op="order", turn=0, action="skip", unit=5, target=[1, 1], **more)

    def move(self, seat, sequence=None, stamp=None, wait=.02, unit=None):
        return self.ask(seat, wait, op="submit", sequence=sequence or self.match.sequence + 1, stamp=ms() if stamp is None else stamp,
                        order=[self.match.turn, seat, unit or 100 + seat, 0, 10 * seat, 5, 0, 0])

    @property
    def commands(self):
        return [" ".join(row["command"].split()[1:3]) for row in self.match.history(0)]

    async def settled(self):
        while self.match.window is not None:
            await asyncio.sleep(.002)

    async def close(self):
        for reader in self.readers:
            reader.feed_eof()
        await asyncio.gather(*self.tasks)
        self.match.log.close()


async def window_start():
    """Stay clear of a window's edge while several clicks arrive."""
    while ms() % 20 > 5:
        await asyncio.sleep(.001)
    return ms()


def movers(entry):
    """The seats that moved in this decision."""
    return [int(n) for n in entry["command"].split()[3::11]]


def quiet():
    coordinator.print = lambda *_, **__: None
