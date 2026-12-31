# Copyright (c) 2026 Alan Wang
"""The turn clock, pauses, absent players, chat commands and votes, with a clock of their own. No game or network."""
import asyncio
import json
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import commands
import rules as match_rules
from rules import ABSENT, BACK, GRACE, LOADING, RETURNING, SILENT, VOTE, MatchRules

WAIT = 120


class Stream:
    def __init__(self):
        self.lines, self.closed = [], False
        self.transport = self

    def abort(self):
        self.closed = True


class Game:
    delegated, busy = False, 0

    def send(self, text):
        words = text.split()
        assert words[:2] == ["match", "view"], text
        return dict(regents=self.regents, clock=40, delegated=self.delegated, routes=[])[words[2]]


class Match:
    """What the rules use of coordinator.Match."""

    def __init__(self, log, seats):
        self.log, self.seats, self.game = log, seats, Game()
        self.game.regents = [0] * seats
        self.clients = {i: Stream() for i in range(seats)}
        self.joined, self.living = set(range(seats)), set(range(seats))
        self.completed, self.verified, self.ready_at = set(), set(), {}
        self.first, self.turn, self.sequence = 0, 1, 7
        self.window = self.held = self.result = None
        self.open_at = match_rules.ms()
        self.regents, self.rescued = [], []

    @staticmethod
    def send(stream, message):
        stream.lines.append(message)

    def try_open(self):
        pass

    def release_held(self):
        pass

    def order(self, seat, request):
        assert request == dict(turn=self.turn, action="complete")
        self.completed.add(seat)

    def regent(self, seat, kind):
        self.regents.append((seat, kind))

    def rescue(self, seat, sequence, cause):
        self.rescued.append((seat, cause))
        return dict(reload=True)


class RulesTest(unittest.TestCase):
    def setUp(self):
        self.log = sqlite3.connect(":memory:")
        self.addCleanup(self.log.close)
        self.now = 1000000.0
        for name, value in (("ms", lambda: self.now), ("print", lambda *_, **__: None)):
            real = getattr(match_rules, name, print)
            setattr(match_rules, name, value)
            self.addCleanup(setattr, match_rules, name, real)

    def start(self, seats=2, **settings):
        """The rules of a match whose turn 1 is open. A second call is a restart."""
        match = Match(self.log, seats)
        match.rules = MatchRules(match, dict(dict(timer="auto", remakeBefore=20, wait=WAIT), **settings))
        return match, match.rules

    def tick(self, rules, seconds=0):
        """Let this much time pass, in the steps that the server takes."""
        until = self.now + 1000 * seconds
        while True:
            asyncio.run(rules.tick())
            if self.now >= until:
                return
            self.now = min(until, self.now + 250)

    def notices(self, match, seat=0):
        return [line["chat"] for line in match.clients[seat].lines if line.get("sender") == -2]

    def leave(self, match, seat):
        match.joined.discard(seat)
        match.rules.disconnected(seat, True)

    def join(self, match, seat):
        match.rules.loads(seat)
        match.joined.add(seat)
        match.rules.joined(seat)

    # Commands

    def test_find(self):
        for text, function in (("/PAUSE ", commands.pause), ("／pause", commands.pause), ("/重开", commands.remake),
                               ("/resume", commands.unpause), ("/what", commands.unknown)):
            self.assertEqual(commands.find(text), (function, ""), text)
        for text in ("hello /pause", "pause"):
            self.assertIsNone(commands.find(text))
        self.assertEqual(commands.find("/who Big Bea "), (commands.who, "Big Bea"))

    def test_every_notice_has_words(self):
        """Each code that the server sends has English and Chinese words in the game."""
        root = Path(__file__).resolve().parents[1]
        script = (root / "ui/Notices.lua").read_text(encoding="utf-8")
        source = "".join((root / "server" / name).read_text(encoding="utf-8") for name in ("rules.py", "commands.py", "coordinator.py"))
        import re
        codes = set(re.findall(r'notice\("(\w+)"', source)) | {"pause", "unpause", "stuck", "rescue", "regent", "returned", "eliminated"}
        self.assertGreater(len(codes), 15)
        for code in codes - {"ping", "roll"}:
            self.assertTrue(re.search(rf"^    {code} = {{", script, re.M) or f"matchSpecial.{code}" in script, code)

    def test_new_command(self):
        """The example in commands.py works."""
        @commands.command("roll")
        def roll(rules, seat, text):
            rules.notice("roll", seat, 4)
        self.addCleanup(commands.COMMANDS.pop, "roll")
        match, rules = self.start()
        self.assertTrue(rules.say(1, "/roll"))
        self.assertEqual(self.notices(match), ["roll|1|4"])

    def test_who_and_help(self):
        match, rules = self.start(4)
        self.tick(rules)
        match.completed = {1}
        rules.regents = [0, 0, ABSENT, 0]
        self.leave(match, 3)
        self.now += RETURNING
        rules.say(0, "/who")
        rules.say(0, "/help")
        rules.say(0, "/dance")
        self.assertEqual(self.notices(match)[-3:], ["who|0:playing,1:done,2:computer,3:away", "help", "unknown"])
        self.assertEqual(self.notices(match, 1), [], "Answers are private")
        self.assertFalse(rules.say(0, "hello"))

    # The clock

    def test_clock_stops_and_survives_a_restart(self):
        match, rules = self.start()
        rules.opened()
        self.tick(rules, 10)
        rules.say(0, "/pause")
        self.tick(rules, 600)
        self.assertEqual((rules.left, rules.expired), (30000, False))
        self.assertEqual(self.notices(match, 1), ["pause|0"])
        _, rules = self.start()
        self.assertTrue(rules.paused)
        rules.opened()
        self.tick(rules, 100)
        self.assertFalse(rules.expired)
        rules.say(1, "/unpause")
        self.tick(rules, 39)
        self.assertFalse(rules.expired)
        self.tick(rules, 1)
        self.assertTrue(rules.expired)
        _, rules = self.start()
        self.assertTrue(rules.expired, "A restart gives no new time")

    def test_no_clock(self):
        for settings, turn in ((dict(timer=0), 1), (dict(timer=30), 0)):
            match, rules = self.start(**settings)
            match.turn = turn  # The first turn has no limit either.
            rules.opened()
            self.assertIsNone(rules.length)
        match, rules = self.start(timer=30)
        rules.opened()
        self.assertEqual(rules.length, 30000)

    def test_empty_match(self):
        match, rules = self.start()
        rules.opened()
        self.tick(rules, 10)
        for seat in (0, 1):
            self.leave(match, seat)
        self.tick(rules, 3600)
        self.assertFalse(rules.expired)
        self.assertEqual(match.regents, [], "Nobody was there to wait")

    def test_silent_at_the_end(self):
        """Time is up. One game closes its own turn. The other is connected but never answers, and is let go."""
        match, rules = self.start()
        rules.opened()
        self.tick(rules, 41)
        match.completed = {0}
        self.tick(rules, GRACE / 1000)
        self.assertTrue(match.clients[1].closed)
        match.rules.disconnected(1, True)
        self.tick(rules, RETURNING / 1000)
        self.assertEqual(match.completed, {0, 1})
        self.assertIn("away|1", self.notices(match))
        self.assertTrue(rules.replaced(1, 7), "Their running game needs a new copy")
        self.join(match, 1)
        self.assertFalse(rules.stands_in(1))

    # Absent players

    def test_wait(self):
        """The match waits for a player, says so, and goes on when they return."""
        match, rules = self.start()
        rules.opened()
        self.tick(rules, 5)
        self.leave(match, 1)
        self.tick(rules, 4)
        self.assertFalse(rules.halted, "A short interruption stops nothing")
        self.tick(rules, 2)
        self.assertTrue(rules.halted)
        self.assertEqual(self.notices(match), [f"hold|1|{WAIT}"])
        left = rules.left
        self.tick(rules, 60)
        self.assertEqual(rules.left, left)
        self.join(match, 1)
        self.tick(rules)
        self.assertEqual((rules.halted, self.notices(match)[-1], match.regents), (False, "back|1", []))

    def test_regent(self):
        """After the wait Civ V plays for them, until they return."""
        match, rules = self.start()
        self.tick(rules)
        self.leave(match, 1)
        self.tick(rules, WAIT + 6)
        self.assertEqual((rules.halted, match.regents, self.notices(match)[-1]), (False, [(1, ABSENT)], "regent|1"))
        match.game.delegated = True
        self.tick(rules, 1)
        self.assertEqual(match.completed, {1})
        self.assertNotIn("away|1", self.notices(match), "They have been told already")
        self.join(match, 1)
        self.tick(rules)
        self.assertEqual((match.regents[-1], self.notices(match)[-1]), ((1, BACK), "returned|1"))

    def test_unpause_ends_the_wait(self):
        match, rules = self.start(4)
        self.tick(rules)
        self.leave(match, 1)
        self.tick(rules, 6)
        self.assertTrue(rules.halted)
        rules.say(0, "/unpause")
        self.tick(rules)
        self.assertEqual((rules.halted, match.regents), (False, [(1, ABSENT)]))

    def test_own_pause_is_not_a_wait(self):
        """Nobody loses their seat during a pause that a player asked for."""
        match, rules = self.start()
        self.tick(rules)
        rules.say(0, "/pause")
        self.leave(match, 1)
        self.tick(rules, 1000)
        self.assertEqual((match.regents, self.notices(match)), ([], ["pause|0"]))

    def test_loading_is_not_absent(self):
        match, rules = self.start()
        self.tick(rules)
        match.joined.discard(1)
        rules.loads(1)
        self.tick(rules, LOADING / 1000 - 1)
        self.assertFalse(rules.halted)
        self.assertEqual(rules.present(), {0, 1})
        self.tick(rules, 10)
        self.assertTrue(rules.halted)

    def test_ended_turn_is_not_waited_for(self):
        match, rules = self.start()
        self.tick(rules)
        match.completed = {1}
        self.leave(match, 1)
        self.tick(rules, 30)
        self.assertFalse(rules.halted)

    def test_first_turn(self):
        """Before the first turn opens, the match simply waits for everyone without a pause."""
        match, rules = self.start()
        match.turn, match.open_at = 0, None
        self.leave(match, 1)
        self.tick(rules, 1000)
        self.assertEqual((rules.halted, match.regents, self.notices(match)), (False, [], []))

    def test_silent_game_loads_again(self):
        """Everyone waits for a connected game that never agrees with the server."""
        match, rules = self.start()
        match.open_at, match.ready_at = None, {0: self.now}
        self.tick(rules, SILENT / 1000 - 1)
        self.assertEqual(match.rescued, [])
        self.tick(rules, 1.5)
        self.assertEqual(match.rescued, [(1, "silent")])
        self.assertIn(dict(reload=True), match.clients[1].lines)

    # Votes

    def test_remake(self):
        match, rules = self.start()
        rules.say(1, "/remake")
        self.assertEqual(self.notices(match), ["vote|remake|1|1|2|30|1"])
        self.assertEqual(self.notices(match, 1), ["vote|remake|1|1|2|30|0"], "Their own vote is in")
        rules.say(1, "/yes")
        self.assertIsNone(rules.over, "One player can't agree twice")
        rules.say(0, "/yes")
        self.assertEqual((rules.over["reason"], self.notices(match)[-1]), ("remake", "passed|remake"))
        self.tick(rules)
        self.assertTrue(rules.done.is_set())
        self.assertEqual(match.clients[0].lines[-1]["over"]["reason"], "remake")
        # The result outlives a restart.
        _, rules = self.start()
        self.assertEqual(rules.over["reason"], "remake")

    def test_remake_has_a_limit(self):
        match, rules = self.start()
        match.first, match.turn = 5, 25
        rules.say(0, "/remake")
        self.assertEqual((rules.vote, self.notices(match)), (None, ["late|25"]))
        match.turn = 24
        rules.say(0, "/remake")
        self.assertIsNotNone(rules.vote)

    def test_vote_ends(self):
        match, rules = self.start(4)
        rules.say(0, "/remake")
        rules.say(1, "/yes")
        self.assertEqual(self.notices(match)[-1], "vote|remake|0|2|3|30|0", "Half is not enough")
        rules.say(2, "/no")
        self.assertIsNotNone(rules.vote)
        rules.say(3, "/no")
        self.assertEqual((rules.vote, self.notices(match)[-1]), (None, "rejected|remake"))
        rules.say(3, "/yes")
        self.assertEqual(self.notices(match, 3)[-1], "novote")
        rules.say(0, "/remake")
        self.tick(rules, VOTE / 1000)
        self.assertEqual((rules.vote, self.notices(match)[-1], rules.over), (None, "expired|remake", None))

    def test_leaving_passes_no_vote(self):
        match, rules = self.start(4)
        self.tick(rules)
        rules.say(0, "/remake")
        rules.say(1, "/yes")
        self.leave(match, 3)
        self.tick(rules, 1)
        self.assertIsNone(rules.over)
        rules.say(2, "/yes")
        self.assertEqual(rules.over["reason"], "remake")

    def test_other_votes(self):
        """A new command can start a vote of some of the players. Only one runs at a time."""
        match, rules = self.start(4)
        done = []
        rules.ask("music", 1, lambda: done.append(1), group={1, 2})
        rules.say(0, "/yes")
        self.assertEqual(self.notices(match)[-1], "novote")
        rules.say(0, "/remake")
        self.assertEqual(self.notices(match)[-1], "busy")
        rules.say(2, "/yes")
        self.assertEqual((done, rules.vote), ([1], None))

    # The end

    def test_last_player(self):
        match, rules = self.start()
        match.living = {1}
        self.tick(rules)
        self.assertEqual((rules.over["reason"], rules.over["winner"], self.notices(match)), ("eliminated", 1, ["eliminated|1"]))
        self.tick(rules, 4)
        self.assertFalse(rules.done.is_set(), "The last messages still have time")
        self.tick(rules, 2)
        self.assertTrue(rules.done.is_set())

    def test_victory(self):
        match, rules = self.start()
        match.result = dict(team=1, victory=2)
        self.tick(rules)
        self.assertEqual(rules.over, dict(reason="victory", turn=1, winner=1, victory=2))
        self.assertEqual(json.loads(self.log.execute("SELECT value FROM rules WHERE name='over'").fetchone()[0]), rules.over)


if __name__ == "__main__":
    unittest.main()
