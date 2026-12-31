# Copyright (c) 2026 Alan Wang
"""The players' side of tests/live.py: real games and connections, without a screen.

Civ V's game core and this repository's client need Windows, so this script
runs with a Windows Python. live.py starts it, under Wine on Linux.
"""
from collections import deque
from contextlib import closing
import json
import mmap
import os
from pathlib import Path
from queue import Empty, Queue
import select
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
from core import GameCore  # noqa: E402

CLIENT = ROOT / "build/client/Civ5Match.exe"
SCRIPTS = [ROOT / "ui" / name for name in ("ServerName.lua", "Notices.lua", "ServerChat.lua")] + [ROOT / "tests/player.lua"]
# What the chat scripts use of Civ V's own chat panel
PANEL = """
matchHeard, matchPings = {}, {}
local g_iChatPlayer, g_iChatTeam = -1, -1
local ChatTargetTypes = {CHATTARGET_PLAYER = 0}
local Network = {SendChat = function() error("The chat went to Civ V's own lobby") end}
local Locale = {GetCurrentLanguage = function() return {Type = "en_US"} end}
local Modding = {OpenUserData = function() return {GetValue = function() return "Ann\\nBob" end} end}
local Events = {GameplayAlertMessage = function() end}
local LuaEvents = {MatchVote = function() end, MatchRemake = function() end,
    MatchPings = function(text) matchPings = {text:match("(%-?%d+)|(%-?%d+)")} end}
local function OnChat(from, _, text) matchHeard[#matchHeard+1] = string.format("[%d,%q]", from, text) end
"""


class Cable:
    """A player's connection to the server, which a test can unplug or slow down."""

    def __init__(self, port):
        self.port, self.plugged, self.wires = port, True, []
        self.delay = 0  # Seconds each way
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.near = self.listener.getsockname()[1]
        Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            near, _ = self.listener.accept()
            try:
                if not self.plugged:
                    raise ConnectionError
                far = socket.create_connection(("127.0.0.1", self.port))
            except OSError:  # Unplugged, or the server is restarting
                near.close()
                continue
            for end in (near, far):
                end.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.wires.append((near, far))
            Thread(target=self.carry, args=(near, far), daemon=True).start()

    def carry(self, near, far):
        late = deque()
        try:
            while True:
                wait = max(0, late[0][0] - monotonic()) if late else None
                for source in select.select((near, far), (), (), wait)[0]:
                    data = source.recv(65536)
                    if not data:
                        return
                    late.append((monotonic() + self.delay, far if source is near else near, data))
                while late and late[0][0] <= monotonic():
                    _, end, data = late.popleft()
                    end.sendall(data)
        except (OSError, ValueError):
            pass
        finally:
            near.close()
            far.close()

    def unplug(self):
        self.plugged = False
        for pair in self.wires:
            for end in pair:
                try:
                    end.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        self.wires.clear()


class Player:
    """One player's client and game. Both start again for each new copy of the match."""

    def __init__(self, folder, seat, invitation):
        self.folder, self.seat, self.copies = folder, seat, 0
        self.invitation = json.loads(invitation.read_text())
        self.cable = Cable(self.invitation["port"])
        self.invitation["port"] = self.cable.near
        self.link = self.game = None
        self.checks, self.corrected = 0, []

    def join(self, *, fault=False, wait=60):
        """Do what client/Seat.cs and MatchPlay.cs do with a copy of Civ V."""
        self.quit()
        self.copies += 1
        run = self.folder / f"seat{self.seat}-{self.copies}"
        run.mkdir()
        until = monotonic() + wait
        while True:
            self.events = Queue()
            log = (run / "client.log").open("ab")
            self.link = subprocess.Popen([CLIENT, "--link"], cwd=run, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log)
            Thread(target=self.read, args=(self.link, self.events), daemon=True).start()
            self.link.stdin.write(json.dumps(self.invitation).encode() + b"\n")
            self.link.stdin.flush()
            line = self.events.get(timeout=60)
            if line:
                break
            code = self.link.wait()
            assert code == 1 and monotonic() < until, f"Seat {self.seat} could not join: {code}"
            sleep(1)
        info = json.loads(line)
        assert info["seat"] == self.seat
        settings = dict(MATCH_LIVE_FRAMES="1", **(dict(MATCH_STEP_FAULT="1") if fault else {}))
        extra = PANEL + "\n".join(path.read_text(encoding="utf-8") for path in SCRIPTS)
        self.game = GameCore(run / "game", "loadgame", run / "Match.Civ5Save", settings=settings, extra=extra)
        with mmap.mmap(-1, 68, tagname=f"Local\\Civ5Match.Seat.{self.game.p.pid}") as binding:
            binding.write(struct.pack("<5iI32s3i", self.seat, info["next"], info["port"], info["turnPort"], info["turn"], info["seed"],
                                      info["room"].encode(), info["completed"], int(info["held"]), info["seats"]))
            assert self.game.send("state")["build"] == info["build"]
            event = self.event()
            assert "joined" in event, event
        return info

    @staticmethod
    def read(link, events):
        for line in link.stdout:
            events.put(line)
        events.put(None)

    def event(self, timeout=30):
        """The next thing the client reports, except that this game agrees with the server's."""
        while True:
            line = self.events.get(timeout=timeout)
            assert line, f"Seat {self.seat}'s client stopped. See client.log in {self.folder}"
            event = json.loads(line)
            if "verified" not in event:
                return event
            self.checks += 1
            if event["correction"]:
                self.corrected.append(event["correction"])

    def quit(self):
        if self.link:
            self.link.stdin.close()
            self.link.wait(timeout=20)
        if self.game:
            self.game.__exit__(None, None, None)
        self.link = self.game = None

    def play(self, text):
        return self.game.send("play " + text)

    def say(self, text):
        assert self.play("say " + text.encode().hex())

    def heard(self, words, sender=-2, seconds=8):
        """Wait until these words are in this player's chat."""
        until = monotonic() + seconds
        while not any(who == sender and words in text for who, text in self.play("heard")):
            assert monotonic() < until, (self.seat, words, self.play("heard"))
            sleep(.05)

    def pinged(self, expected, seconds=12):
        until = monotonic() + seconds
        while not ((pings := self.play("pings")) and expected(*pings)):
            assert monotonic() < until, (self.seat, pings)
            sleep(.05)
        return pings


class ClientPlayer(Player):
    """A player with the whole program Civ5Match.exe. This class answers it like ui/MatchScreen.lua,
    with this process in the place of Civ V's menu and a game without a screen for each map."""

    def __init__(self, folder, seat, invitation):
        super().__init__(folder, seat, invitation)
        self.profile = folder / "profile"
        program = folder / "program"
        program.mkdir()
        shutil.copy(CLIENT, program)
        if not Path(os.environ["SystemRoot"], "System32/winsqlite3.dll").exists():  # Wine has none.
            shutil.copy(Path(sys.base_prefix, "DLLs/sqlite3.dll"), program / "winsqlite3.dll")
        self.program = subprocess.Popen([program / CLIENT.name, invitation, "--game", str(os.getpid()), "--profile", self.profile],
                                        stdout=(folder / "program.log").open("wb"), stderr=subprocess.STDOUT)
        self.loaded = None

    def value(self, name, text=None):
        with closing(sqlite3.connect(self.profile / "ModUserData/Civ5 Match-1.db", timeout=5)) as data, data:
            if text is not None:
                data.execute("INSERT OR REPLACE INTO SimpleValues VALUES (?, ?)", (name, text))
            return (data.execute("SELECT Value FROM SimpleValues WHERE Name=?", (name,)).fetchone() or [None])[0]

    def until(self, phase, code="", seconds=60):
        """Answer the program until it says this. If it wants a map loaded, do so."""
        until = monotonic() + seconds
        while True:
            assert monotonic() < until and self.program.poll() is None, (phase, code, self.state())
            state = self.state()
            if state:
                _, now, ask, load, save, message, _ = state
                if ask:
                    self.value("seen", f"{ask}|{'game' if self.game else 'menu'}")
                if now == "load" and load != self.loaded:
                    self.loaded = load
                    self.start(Path(save))
                if (now, message) == (phase, code):
                    return
            sleep(.2)

    def state(self):
        try:
            text = self.value("state")
        except sqlite3.OperationalError:  # The program has not made the file yet.
            return None
        return text and text.split("\n")

    def start(self, save):
        """Load the map. Civ V would do so in the process that the program knows."""
        if self.game:
            self.game.__exit__(None, None, None)
        with mmap.mmap(-1, 68, tagname=f"Local\\Civ5Match.Seat.{os.getpid()}") as binding:
            seat = binding.read(68)
        self.copies += 1
        extra = PANEL + "\n".join(path.read_text(encoding="utf-8") for path in SCRIPTS)
        self.game = GameCore(self.folder / f"game{self.copies}", "loadgame", save, settings=dict(MATCH_LIVE_FRAMES="1"), extra=extra)
        with mmap.mmap(-1, 68, tagname=f"Local\\Civ5Match.Seat.{self.game.p.pid}") as binding:
            binding.write(seat)
            self.game.send("state")

    def to_menu(self):
        self.game.__exit__(None, None, None)
        self.game = None

    def quit(self):
        self.program.kill()
        self.program.wait()
        super().quit()


class Table:
    def __init__(self, folder):
        self.settings = json.loads((folder / "match.json").read_text(encoding="utf-8"))
        run = folder / "players"
        run.mkdir()
        self.invitations = sorted((folder / "invitations").iterdir())
        self.players = [Player(run, seat, path) for seat, path in enumerate(self.invitations)]
        self.decisions = 0

    def everyone(self, act):
        """Let every player do this at the same time."""
        results = [None] * len(self.players)

        def run(i, player):
            try:
                results[i] = act(player), None
            except BaseException as error:
                results[i] = None, error
        threads = [Thread(target=run, args=item) for item in enumerate(self.players)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for _, error in results:
            if error:
                raise error
        return [value for value, _ in results]

    def join(self, **more):
        return self.everyone(lambda player: player.join(**more))

    def opening(self, turn):
        """The turn starts at the same moment for everyone."""
        events = [player.event() for player in self.players]
        assert all(event.get("opened") == turn for event in events), (turn, events)
        times = [event["server"] for event in events]
        assert max(times) - min(times) <= 1.01, events
        # Both programs read the same performance counter.
        while time_ms() < max(event["deadline"] for event in events):
            sleep(.005)

    def decision(self):
        """Every game applies the same next order."""
        events = [player.event() for player in self.players]
        assert "command" in events[0] and all(event == events[0] for event in events), events
        self.decisions += 1
        return events[0]["command"]

    def orders(self, player):
        """Give everything that this turn needs, then end it. Return what was ordered."""
        done = []
        while not done or done[-1] != "end":
            done.append(player.play("next"))
            try:
                command = self.decision().split()
                while done[-1] == "end" and command[1] == "resume":
                    # Units go on along their routes before the turn ends.
                    assert command[3] == str(player.seat), (done, command)
                    done.insert(-1, "resume " + command[4])
                    if player.play("idle"):
                        done.pop()  # One arrived with movement left. As in Civ V, it needs an order before the turn can end.
                    else:
                        command = self.decision().split()
            except Empty:
                raise RuntimeError(f"Seat {player.seat}'s game did not send {done[-1]}: {player.play('stuck')}") from None
            if done[-1].startswith("resume"):
                continue
            assert command[3 if command[1] == "steps" else 2] == str(player.seat), (done, command)
            assert command[1] == dict(end="complete", branch="policy").get(done[-1].split()[0], done[-1].split()[0]), (done, command)
        return done

    def turn(self, turn, first=lambda player: None):
        for player in self.players:
            first(player)
            print("Turn", turn, "seat", player.seat, ", ".join(self.orders(player)), flush=True)
        self.opening(turn + 1)

    def over(self, reason):
        for player in self.players:
            event = player.event()
            assert event.get("over", {}).get("reason") == reason, event


def time_ms():
    from time import perf_counter
    return perf_counter() * 1000


def talk(table):
    """Chat commands, a rejected and an accepted vote, and a new map in the running match."""
    ann, bob = table.players
    first = table.join()
    table.opening(0)
    ann.say("good luck, [COLOR_RED]Bob")
    bob.heard("good luck, ［COLOR_RED］Bob", sender=0)
    ann.say("/dance")
    ann.heard("Unknown command")
    ann.say("/help")
    ann.heard("/remake: vote for a new map")
    ann.say("/who")
    ann.heard("Ann (You): playing; Bob: playing")
    bob.say("／pause")  # The slash of a Chinese keyboard
    ann.heard("Bob paused the match")
    assert ann.play("timer")[0]
    ann.say("/unpause")
    bob.heard("Ann resumed the match")
    assert not any("Unknown" in text or "playing" in text for _, text in bob.play("heard")), "Answers are private"
    ann.say("/remake")
    bob.heard("Remake the map? 1/2 votes")
    bob.say("/no")
    ann.heard("did not pass")
    ann.say("/yes")
    ann.heard("There is no vote for you")
    table.turn(0)
    ann.say("/remake")
    bob.heard("Remake the map? 1/2 votes")
    bob.say("/yes")
    table.over("remake")
    # The same invitations lead to the new map.
    began = monotonic()
    second = table.join()
    print("The new map was open after", round(monotonic() - began), "seconds", flush=True)
    assert all(info["turn"] == 0 and info["next"] == 1 and info["room"] != first[0]["room"] for info in second), second
    table.opening(0)
    for turn in range(3):
        table.turn(turn)


def war(table):
    """Two warriors meet and fight. One game needs a correction, one loses its connection and one player leaves and returns."""
    ann, bob = table.players
    for attempt in range(6):
        ann.join(fault=True), bob.join()
        table.opening(0)
        distance = ann.play("distance")
        print("The warriors are", distance, "tiles apart", flush=True)
        if 0 < distance <= 25:
            break
        for player in table.players:
            player.say("/remake")
        table.over("remake")
    table.turn(0)
    bob.cable.unplug()
    sleep(1)
    bob.cable.plugged = True
    assert "joined" in bob.event(20)
    table.turn(1)
    print("Bob's connection came back", flush=True)

    attacks, corrected = [], []

    def march(player):
        while step := player.play("march"):
            before = health(table)
            assert player.play("move {} {} {}".format(*step)), step
            command = table.decision()
            for other in table.players:
                if (row := other.play("corrections")) and row[0] != row[1]:
                    assert row[2] == row[1], row
                    corrected.append(other.seat)
                    print("Seat", other.seat, "had", row[0], "movement points left instead of", row[1], flush=True)
            if len(command.split()) <= 3:
                break  # The tile was taken or can't be entered.
            if health(table) != before:
                attacks.append((player.seat, before, health(table)))
                print("Seat", player.seat, "attacked", before, "->", health(table), flush=True)

    turn, fighting = 2, False
    while len(attacks) < 2:
        assert turn < 45, "The warriors never met"
        if not fighting and ann.play("met"):
            assert ann.play("war")
            assert table.decision() == "match war 0 1"
            fighting = True
            print("Ann declared war on turn", turn, flush=True)
        table.turn(turn, march)
        turn += 1
    assert corrected == [ann.seat], corrected
    bob.quit()
    info = bob.join()
    assert info["turn"] == turn, info
    event = bob.event()
    assert event.get("opened") == turn, event
    assert ann.play("fighting") and bob.play("fighting")
    table.turn(turn, march)
    print("Bob left and came back", flush=True)


def health(table):
    return [{unit["id"]: unit["hp"] for unit in player.game.send(f"match view {player.seat}")["player"]["units"]} for player in table.players]


def away(table):
    """The server restarts in the middle of a turn, the timer runs out, and Civ V plays for someone who is gone."""
    ann, bob = table.players
    seconds, wait = table.settings["timer"], table.settings["wait"]
    table.join()
    table.opening(0)
    assert ann.play("timer")[1:] == [-1, -1], "The first turn has no limit"
    ann.play("next")
    assert table.decision().startswith("match found 0")
    print("@crash", flush=True)  # live.py kills the server and everything it runs.
    for player in table.players:
        assert "joined" in player.event(90)
    table.turn(0)
    print("The match went on after the server was killed", flush=True)

    unit, x, y = ann.play("near")
    began = monotonic()
    assert ann.play(f"move {unit} {x} {y}")
    assert table.decision().startswith("match steps ")
    print("A move takes", round(monotonic() - began, 2), "seconds", flush=True)
    # Nobody ends this turn. Both games do so once their time is up.
    assert 0 < ann.play("timer")[1] <= ann.play("timer")[2] == seconds * 1000
    assert sorted(table.decision() for _ in "ab") == ["match complete 0", "match complete 1"]
    table.opening(2)

    # A slow player holds up only their own orders.
    bob.cable.delay = .2
    print("Pings with a slow player", ann.pinged(lambda a, b: 0 <= a < 150 and 400 <= b < 800), flush=True)
    bob.cable.delay = 0

    bob.cable.unplug()
    ann.heard("The match waits up to", seconds=15)
    assert ann.play("timer")[0], "The clock stands still while the match waits"
    ann.heard("a Deity AI plays for them", seconds=wait + 15)
    seen = []
    while "opened" not in (event := ann.event()) or event["opened"] < 4:
        seen.append(event.get("command", ""))
    assert "match regent 1 1" in seen and ann.play("regents") == [0, 1], seen
    print("Civ V plays for Bob", flush=True)
    bob.cable.plugged = True
    while "reload" not in (event := bob.event(30)):
        assert "over" not in event, event
    info = bob.join()
    ann.heard("Bob is back and plays again", seconds=30)
    # The running game was too old, so Bob has a new copy. It takes part again from the next turn.
    turns = {player.seat: 0 for player in table.players}
    until = monotonic() + 90
    while min(turns.values()) < info["turn"] + 2:
        for player in table.players:
            if turns[player.seat] < info["turn"] + 2:
                turns[player.seat] = max(turns[player.seat], player.event().get("opened", 0))
        assert monotonic() < until, turns
    assert ann.play("regents") == bob.play("regents") == [0, 0]
    print("Bob plays again on turn", min(turns.values()), flush=True)


def long(table):
    """An ordinary game for many turns, where both games must agree with the server after every order."""
    table.join()
    table.opening(0)
    for turn in range(TURNS):
        table.turn(turn)
    size = len(json.dumps(table.players[0].game.send("match view 0"), separators=(",", ":")))
    print("A player's state report has", size, "bytes", flush=True)
    assert size > 1024, "Too small to need the parts in dll/LiveView.inl"


def client(table):
    """One player uses the whole program: join from the menu, leave, return with the button, and move on to a new map."""
    ann, _ = table.players
    folder = ann.folder / "bob"
    folder.mkdir()
    bob = ClientPlayer(folder, 1, table.invitations[1])
    # Ann's game also reports what Bob orders.
    table.players[1:] = []
    try:
        ann.join()
        bob.until("close")
        table.opening(0)
        assert bob.value("names") == "Ann\nBob"
        for player in (ann, bob):
            print(", ".join(table.orders(player)), flush=True)
        table.opening(1)
        table.orders(ann)
        bob.to_menu()
        bob.until("show", "left")
        print("Bob is in the menu", flush=True)
        bob.value("pressed", "1")
        bob.until("close")
        table.orders(bob)
        table.opening(2)
        print("Bob is back and has ended the turn", flush=True)
        ann.say("/remake")
        bob.say("/yes")
        table.over("remake")
        bob.until("show", "remake")
        ann.join()
        bob.until("close")
        table.opening(0)
        for player in (ann, bob):
            table.orders(player)
        table.opening(1)
        print("Both are on the new map", flush=True)
    finally:
        bob.quit()


TURNS = 40


if __name__ == "__main__":
    name, folder = sys.argv[1], Path(sys.argv[2])
    table = Table(folder)
    try:
        dict(talk=talk, war=war, away=away, long=long, client=client)[name](table)
        print(f"Passed {name}: {table.decisions} orders, {sum(p.checks for p in table.players)} state checks,",
              f"corrections {[p.corrected for p in table.players]}", flush=True)
    finally:
        for player in table.players:
            player.quit()
