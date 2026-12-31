# Copyright (c) 2026 Alan Wang
"""The order of clicks, taking back End Turn, restarts and comparisons. No game or network."""
import asyncio
from collections import Counter
from pathlib import Path
from random import Random
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fake_core import Core, Table, movers, quiet, start, window_start
import coordinator
from coordinator import ms
import orders
import repair
from windows import midpoint, order


class MatchTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        quiet()
        folder = TemporaryDirectory(prefix="civ5-test-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    async def table(self, seats=2, **more):
        return await Table(self.folder, seats, **more).ready()

    # Windows

    async def test_crowded(self):
        """Five clicks of one window settle one by one, right after each other. A later one keeps its own window."""
        table = await self.table(8)
        match, stamp = table.match, await window_start()
        for seat in (6, 1, 4, 0, 3):
            await table.move(seat, 1, stamp, wait=0)
        await asyncio.sleep(.03)
        await table.move(7, 1, wait=0)
        while len(match.history(0)) < 6:
            await asyncio.sleep(.001)
            self.assertLess(ms(), midpoint(stamp) + 400)
        rows = match.history(0)
        self.assertEqual([len(movers(row)) for row in rows], [1] * 6)
        self.assertEqual(sorted(sum(map(movers, rows[:5]), [])), [0, 1, 3, 4, 6])
        self.assertEqual(movers(rows[5]), [7])
        for n in range(5):
            self.assertEqual(rows[n]["waiting"], sorted(sum(map(movers, rows[n+1:]), [])))
        self.assertNotIn("waiting", rows[5])
        centers = [int(row["command"].split()[2]) for row in rows]
        self.assertEqual(len(set(centers[:5])), 1)
        self.assertGreater(centers[5], centers[0])
        live = [line for line in table.lines(2) if "command" in line]
        self.assertEqual([line["applyAt"] - center for line, center in zip(live, centers)], [200] * 6)
        self.assertEqual(match.log.execute("SELECT COUNT(*) FROM pending_window").fetchone(), (0,))
        await table.close()

    async def test_distant(self):
        """A click that needs longer than its window joins the earliest open one. An old one is refused."""
        table = await self.table()
        match = table.match
        for turn, late in enumerate((170, 400, 900)):
            now = ms()
            await table.move(turn % 2, stamp=now - late, wait=0)
            while len(match.history(0)) <= turn:
                await asyncio.sleep(.001)
                self.assertLess(ms(), now + 150)
            center = int(match.history(0)[turn]["command"].split()[2])
            self.assertEqual(movers(match.history(0)[turn]), [turn % 2])
            self.assertTrue(now <= center + 100 <= now + 30, (now, center))
        await table.move(0, stamp=ms() - 1500, wait=0)
        while len(match.history(0)) < 4:
            await asyncio.sleep(.001)
        self.assertEqual(movers(match.history(0)[3]), [])
        await table.close()

    async def test_repeated(self):
        """A click that was overtaken is sent again. It counts once."""
        table = await self.table()
        match, stamp = table.match, await window_start()
        await table.move(0, 1, stamp)
        await table.settled()
        await table.move(1, 2, wait=0)
        await asyncio.sleep(.01)
        await table.move(1, 2, wait=0)
        await asyncio.sleep(.01)
        await table.settled()
        for late in (stamp, ms()):
            await table.move(1, 2, late)  # Still on its way when the move was decided
        await table.move(1, 3, unit=109)  # The click that waited behind it
        await table.settled()
        units = [entry["command"].split()[4::11] for entry in match.history(0)]
        self.assertEqual(units, [["100"], ["101"], ["109"]])
        await table.close()

    async def test_contested_choice(self):
        """Two players choose the same belief in one window. Both draw lots, and one who leaves costs the other nothing."""
        table = await self.table()
        match, played = table.match, []
        match.order = lambda seat, request, apply_at: played.append((seat, apply_at))
        pick = dict(action=min(orders.CONTESTED), turn=0)
        real, orders.contested = orders.contested, lambda request: True
        self.addCleanup(setattr, orders, "contested", real)
        now = await window_start()
        await asyncio.gather(match.contest(0, dict(pick, stamp=now - 170), now), match.contest(1, dict(pick, stamp=now - 90), now))
        self.assertEqual(sorted(seat for seat, _ in played), [0, 1])
        self.assertEqual(len({at for _, at in played}), 1)
        for stamp in (ms() - 1500, ms() + 50):
            await match.contest(0, dict(pick, stamp=stamp), ms())
            self.assertTrue(table.lines(0)[-1]["rejected"])
        self.assertEqual(len(played), 2)
        now = await window_start()
        both = asyncio.gather(match.contest(0, dict(pick, stamp=now), now), match.contest(1, dict(pick, stamp=now), now))
        await asyncio.sleep(0)
        stream = match.clients.pop(0)
        await both
        self.assertEqual([seat for seat, _ in played[2:]], [1])
        match.clients[0] = stream
        await table.close()

    def test_fair(self):
        """Every order of three players is equally likely, whoever arrives first."""
        draw, seen = Random(1), Counter()
        for _ in range(6000):
            seen[tuple(seat for seat, _ in order([(150, 5, 112), (130, 2, 118), (190, 7, 110)], draw))] += 1
        self.assertEqual(len(seen), 6)
        self.assertGreater(min(seen.values()), 850)

    async def test_interrupted(self):
        """A restart between two decisions of one window releases the clicks still waiting."""
        table = await self.table(4)
        stamp = await window_start()
        for seat in range(4):
            await table.move(seat, 1, stamp, wait=0)
        while not table.match.history(0):
            await asyncio.sleep(0)
        table.match.timer.cancel()
        for task in table.tasks:
            task.cancel()
        await asyncio.gather(*table.tasks, return_exceptions=True)
        table.match.log.close()
        match, _ = start(self.folder, 4)
        first, second = match.history(0)
        self.assertEqual((len(first["waiting"]), second["command"], match.sequence), (3, "match cancel", 2))
        match.log.close()

    async def test_only_own_orders(self):
        """Nobody can order another player's units."""
        table = await self.table()
        await table.ask(0, .15, op="submit", sequence=1, stamp=ms(), order=[0, 1, 101, 0, 10, 5, 0, 0])
        self.assertEqual(table.commands, ["cancel"])
        await table.close()

    # End Turn

    async def test_take_back(self):
        """A choice, a move and the button each take back End Turn. Civ V's own steps do not."""
        table = await self.table()
        match = table.match
        await table.end(0)
        self.assertTrue((await table.ask(0, op="order", turn=0, action="resume", order=[0, 0, 5, 1, 1, 0, 0]))["stale"])
        self.assertTrue((await table.ask(0, op="order", turn=1, action="reopen"))["stale"], "Another turn's click")
        self.assertEqual((match.completed, table.commands), ({0}, ["complete 0"]))
        await table.skip(0)
        self.assertEqual(table.commands, ["complete 0", "reopen 0", "skip 0"])
        self.assertFalse(match.completed)
        await table.end(0)
        # The click was made before this game had seen its own End Turn or the reopening.
        await table.move(0, 4)
        await table.settled()
        self.assertEqual(table.commands[3:5], ["complete 0", "reopen 0"])
        self.assertEqual(movers(match.history(0)[5]), [0])
        await table.end(0)
        self.assertEqual((await table.ask(0, op="order", turn=0, action="reopen"))["command"], "match reopen 0")
        again = await table.ask(0, op="order", turn=0, action="reopen")
        self.assertTrue(again["stale"] and "ending" not in again)
        self.assertEqual(table.commands[-1], "reopen 0")
        await table.close()

    async def test_take_back_in_a_window(self):
        """A move which takes back End Turn keeps its place in a window that another player opened."""
        table = await self.table(3)
        match = table.match
        await table.end(0)
        stamp = await window_start()
        await table.move(1, 2, stamp, wait=0)
        await table.move(0, 2, stamp, wait=0)
        await asyncio.sleep(.01)
        self.assertEqual((table.commands, match.window["sequence"]), (["complete 0", "reopen 0"], 3))
        self.assertEqual(match.log.execute("SELECT sequence FROM pending_window").fetchall(), [(3,)])
        await table.move(2, 2, stamp, wait=0)
        await asyncio.sleep(.01)
        await table.settled()
        rows = match.history(2)
        self.assertEqual(sorted(sum(map(movers, rows), [])), [0, 1, 2])
        self.assertEqual(rows[0]["command"].split()[2], rows[1]["command"].split()[2], "One window for all three")
        self.assertEqual(match.log.execute("SELECT COUNT(*) FROM pending_window").fetchone(), (0,))
        await table.close()

    async def test_closing(self):
        """The last End Turn wins or loses against a click, never both. A late click gets an answer."""
        table = await self.table()
        match = table.match
        await table.end(0)
        match.verified = {0, 1}
        # Both messages are on the wire. The server takes them one after the other.
        await table.ask(1, 0, op="order", turn=0, action="complete")
        await table.skip(0)
        self.assertEqual((match.held, table.commands), (1, ["complete 0"]))
        for seat in (0, 1):
            reply = await table.skip(seat)
            self.assertTrue(reply["stale"] and "ending" not in reply)
            self.assertTrue((await table.move(seat))["rejected"])
        self.assertIsNone(match.window)
        match.verified = {0, 1}
        match.release_held()
        self.assertEqual((match.turn, match.sequence, match.completed), (1, 2, set()))
        self.assertTrue((await table.ask(0, op="order", turn=0, action="reopen"))["stale"], "The next turn has begun")
        await table.close()

    async def test_refused_take_back(self):
        """No click undoes the clock, a pause, Civ V playing a seat or a turn that the server has closed."""
        table = await self.table()
        match, rules = table.match, table.match.rules
        await table.end(0)
        for name, value in (("expired_turn", 0), ("paused", True), ("over", dict(reason="test")), ("standing", [0, [0]]), ("regents", [1, 0])):
            before = getattr(rules, name)
            setattr(rules, name, value)
            self.assertTrue((await table.skip(0))["stale"], name)
            self.assertTrue((await table.move(0))["rejected"], name)
            self.assertEqual((table.commands, match.completed, match.window), (["complete 0"], {0}, None), name)
            setattr(rules, name, before)
        await table.skip(0)
        self.assertEqual(table.commands, ["complete 0", "reopen 0", "skip 0"])
        await table.close()

    # Restarts

    async def test_restart(self):
        """A restart and a returning game both read the reopened turn from the journal."""
        table = await self.table()
        await table.end(0)
        await table.ask(0, op="order", turn=0, action="reopen")
        await table.end(1)
        await table.close()
        table = await self.table()
        match = table.match
        self.assertEqual(table.core.orders, ["match complete 0", "match reopen 0", "match complete 1"])
        self.assertEqual(match.completed, {1})
        match.joined.discard(0)
        await table.ask(0, op="catchup", room=match.room, build=match.build, sequence=1, opened=0)
        sent = [line for line in table.lines(0) if "orders" in line][-1]
        self.assertEqual([o["command"] for o in sent["orders"]], ["match reopen 0", "match complete 1"])
        await table.close()

    async def test_opening_after_restart(self):
        """After a restart, a game already in its turn releases a returning opponent."""
        table = await self.table(core=Core(2, 1))
        match = table.match
        match.joined.clear()
        join = dict(op="catchup", room=match.room, build=match.build, sequence=0)
        view = match.game.send("match view 0")
        # An opening from an earlier turn says nothing about this one.
        await table.ask(1, **join, opened=0)
        self.assertEqual(await table.ask(1, op="report", sequence=0, observed=view), dict(matched=True))
        await table.ask(1, op="ready", sequence=0, turn=1)
        self.assertEqual((match.ready_at.keys(), match.open_at), ({1}, None))
        # The other game kept playing. Its lost click is released, then the opening follows.
        await table.ask(0, .2, **join, opened=1, selection=1, stamp=ms())
        self.assertEqual(table.commands, ["cancel"])
        opening = [line for line in table.lines(1) if "opens" in line]
        self.assertEqual([(line["turn"], line["sequence"]) for line in opening], [(1, 1)])
        self.assertFalse([line for line in table.lines(0) if "opens" in line], "This game has its start already")
        await table.close()

    async def test_wrong_match(self):
        """A game from another build or room can't join."""
        table = await self.table()
        match = table.match
        match.joined.clear()
        for room, build in ((match.room, "other"), ("b" * 32, match.build)):
            self.assertEqual(await table.ask(0, op="catchup", room=room, build=build, sequence=0), dict(incompatible=True))
        self.assertTrue((await table.skip(0))["incompatible"], "Nothing works before joining")
        self.assertEqual((match.joined, table.commands), (set(), []))
        await table.close()

    # Eliminated players

    async def test_eliminations(self):
        """Two players fall while the others have ended their turn. Everyone left checks before the next turn."""
        table = await self.table(6)
        match, core = table.match, table.core
        for seat in (0, 1, 2, 5):
            await table.end(seat)
        self.assertEqual((match.completed, match.held), ({0, 1, 2, 5}, None))
        await window_start()
        await table.move(3, wait=0)
        await asyncio.sleep(.01)
        core.alive[1] = core.alive[3] = core.alive[4] = False
        await table.settled()
        self.assertEqual((match.living, match.held), ({0, 2, 5}, 0))
        self.assertEqual([row["eliminated"] for row in match.history(4)], [[1, 3, 4]])
        for seat in range(6):
            # The survivors get the hold after the order. The others get their defeat.
            self.assertEqual("held" in table.lines(seat)[-1], seat in match.living, seat)
        match.verified = {0, 2}
        match.release_held()
        self.assertEqual(match.turn, 0)
        match.verified.add(5)
        match.release_held()
        self.assertEqual((match.turn, core.orders[-1], match.held), (1, "match advance", None))
        with match.log:
            match.log.execute("INSERT INTO checkpoint VALUES (?, 1, 'build', ?)", (match.sequence, b"save"))
        await table.close()
        # A restart from the checkpoint reads every loss again.
        core = Core(6, 1)
        core.alive = [True, False, True, False, False, True]
        match, _ = start(self.folder, 6, core=core)
        self.assertEqual((match.living, match.lost), ({0, 2, 5}, {1: 5, 3: 5, 4: 5}))
        match.log.close()

    def test_rivals(self):
        """An order aimed at a player names another one who still plays."""
        living = {0, 1, 3}  # Player 2 has lost, but a technology stolen from them earlier can still be chosen.
        self.assertEqual([orders.rival(0, dict(action="steal", target=i), living, 4) for i in range(5)], [False, True, True, True, False])
        self.assertEqual([orders.rival(0, dict(action="workswap", partner=i), living, 4) for i in range(5)], [False, True, False, True, False])

    # Failures

    async def failed(self, broken, act):
        """The game core fails on an order. It never enters the journal, and after the restart it is refused."""
        class Stopped(BaseException):
            pass
        stops = []

        def stop(code):
            stops.append(code)
            raise Stopped
        real = coordinator.os._exit
        coordinator.os._exit = stop
        self.addCleanup(setattr, coordinator.os, "_exit", real)
        table = await self.table()
        await table.skip(1)
        asyncio.get_running_loop().set_exception_handler(lambda *_: None)
        table.core.broken = broken
        await act(table)
        while not stops:
            await asyncio.sleep(.005)
        self.assertEqual((stops, table.commands), ([70], ["skip 1"]))
        # The process is gone here. Its players connect to the next one.
        table.match.log.close()
        for task in table.tasks:
            task.cancel()
        await asyncio.gather(*table.tasks, return_exceptions=True)
        table = await self.table()
        self.assertEqual((table.commands[0], len(table.match.refused)), ("skip 1", 1))
        table.core.broken = broken
        await act(table)
        await table.settled()
        reply = table.lines(0)[-1]
        self.assertTrue(reply.get("rejected") or reply["command"].split()[1] in ("steps", "cancel") and len(reply["command"].split()) <= 3)
        table.core.broken = "?"
        await table.move(0, unit=107)
        await table.settled()
        self.assertEqual(movers(table.match.history(0)[-1]), [0])
        # Another turn, another try.
        await table.end(0)
        await table.end(1)
        table.match.verified = {0, 1}
        table.match.release_held()
        self.assertEqual((table.match.turn, table.match.refused), (1, set()))
        await table.close()

    async def test_failed_move(self):
        await self.failed("match judge", lambda table: table.move(0))

    async def test_failed_choice(self):
        await self.failed("match skip 0", lambda table: table.skip(0))

    async def test_unrepeatable_order(self):
        """A restart goes on without a confirmed order that can't be repeated."""
        table = await self.table()
        await table.skip(1)
        await table.skip(0)
        await table.close()
        core = Core(2)
        core.broken = "match skip 1"
        table = await self.table(core=core)
        self.assertEqual((core.orders, table.match.sequence), (["match skip 0 5 1 1"], 2))
        await table.close()

    async def test_rescue(self):
        """A player's game that can't go on loads the match four times within ten minutes. The fifth time it is left out."""
        table = await self.table()
        await table.skip(0)
        for _ in range(2):  # The player may then try again.
            replies = [await table.ask(1, op="rescue", sequence=0, cause="refused") for _ in range(5)]
            self.assertEqual(replies, [dict(reload=True)] * 4 + [dict(over=dict(reason="stuck"))])
        for _ in range(4):
            await table.ask(1, op="rescue", sequence=0, cause="refused")
        table.match.rescues[1][0] -= coordinator.RESCUE_TIME
        self.assertEqual(await table.ask(1, op="rescue", sequence=0, cause="refused"), dict(reload=True), "An old one no longer counts")
        await table.close()

    # Chat and comparison

    async def test_chat(self):
        table = await self.table(3)
        await table.ask(0, op="chat", text="  hello \n all\u3000", to=-1)
        self.assertEqual([table.lines(i)[-1] for i in range(3)], [dict(sender=0, chat="hello all", to=-1)] * 3)
        await table.ask(0, op="chat", text="secret", to=2)
        self.assertEqual([table.lines(i)[-1]["chat"] for i in range(3)], ["secret", "hello all", "secret"])
        for text, to in (("x", 0), ("x", 3), ("x", -2), ("x", True), ("", -1), ("x" * 256, -1), (5, -1)):
            self.assertEqual(await table.ask(0, op="chat", text=text, to=to), dict(sender=-1, chat=""), (text, to))
        self.assertEqual(table.lines(1)[-1]["chat"], "hello all")
        table.match.joined.discard(2)
        self.assertEqual((await table.ask(0, op="chat", text="hi", to=2))["chat"], "gone|2")
        await table.close()

    async def test_compare(self):
        table = await self.table()
        view = table.match.game.send("match view 0")
        ask = lambda **seen: table.ask(0, op="report", sequence=0, observed=dict(view, **seen))
        self.assertEqual(await ask(), dict(matched=True))
        self.assertEqual(table.match.verified, {0})
        table.core.view["seed"] = 5
        self.assertEqual((await ask(seed=repair.next_seed(5)))["random"], [0, repair.next_seed(5), 5])
        self.assertEqual((table.match.verified, await ask(seed=9)), (set(), dict(unhandled=True)))
        self.assertEqual(repair.gaps(dict(a=[dict(x=3)]), dict(a=[dict(x=4)])), [("a.0.x", 3, 4)])
        await table.close()


if __name__ == "__main__":
    unittest.main()
