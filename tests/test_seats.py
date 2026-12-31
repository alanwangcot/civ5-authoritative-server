# Copyright (c) 2026 Alan Wang
"""Invitations and connections over TLS on this computer. No game. Needs openssl."""
import asyncio
import hashlib
import json
import logging
from pathlib import Path
import socket
import ssl
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import seats


class Match:
    def __init__(self):
        self.clients, self.joined = {}, set()

    async def connect(self, seat, reader, writer):
        self.clients[seat] = writer
        try:
            while line := await reader.readline():
                if line == b"join\n":
                    self.joined.add(seat)
                writer.write(line)
        except ConnectionError:
            pass
        finally:
            self.joined.discard(seat)
            self.clients.pop(seat)
            writer.close()


class SeatsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = TemporaryDirectory(prefix="civ5-test-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        with socket.create_server(("127.0.0.1", 0)) as free:
            port = free.getsockname()[1]
        self.settings = dict(address="localhost", listen="127.0.0.1", port=port, players=[dict(name="Ann"), dict(name="Bob ../b")])
        self.paths = seats.invite(self.folder, self.settings, "build")
        self.invitations = [json.loads(path.read_text()) for path in self.paths]
        self.match, self.writers = Match(), []
        real, seats.JOIN_SECONDS = seats.JOIN_SECONDS, 1
        self.addCleanup(setattr, seats, "JOIN_SECONDS", real)
        self.server = await seats.listen(self.match, self.folder, self.settings)
        self.context = ssl.create_default_context(cafile=str(self.folder / "match.crt"))

    async def asyncTearDown(self):
        for writer in self.writers:
            writer.transport.abort()
        self.server.close()
        await asyncio.sleep(.05)

    async def enter(self, line):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.settings["port"], ssl=self.context,
                                                       server_hostname="localhost", limit=1 << 20)
        self.writers.append(writer)
        writer.write(line if isinstance(line, bytes) else json.dumps(dict(ticket=line)).encode() + b"\n")
        return json.loads(await asyncio.wait_for(reader.readline(), 5)), reader, writer

    async def test_invitations(self):
        self.assertEqual([path.name for path in self.paths], ["1-Ann.civ5join", "2-Bobb.civ5join"])
        first, second = self.invitations
        self.assertNotEqual(first["ticket"], second["ticket"])
        der = ssl.PEM_cert_to_DER_cert((self.folder / "match.crt").read_text())
        self.assertEqual({first["certificate"], second["certificate"]}, {hashlib.sha256(der).hexdigest()})
        for path in (*self.paths, self.folder / "tickets.json"):
            self.assertEqual(path.stat().st_mode & 0o77, 0, "Only the owner can read it") if sys.platform != "win32" else None

    async def test_strangers(self):
        ticket = self.invitations[0]["ticket"]
        for line in ("0" * 64, ticket[:-1], "é", b"[]\n", b"hello\n", json.dumps(dict(ticket=ticket, seat=1)).encode() + b"\n",
                     json.dumps(dict(ticket=[ticket])).encode() + b"\n", b"x" * 200):
            self.assertEqual((await self.enter(line))[0], dict(denied=True), line)
        self.assertEqual(self.match.clients, {})

    async def test_seat_is_released(self):
        """Only a connection that never joined gives up its seat."""
        reply, idle, _ = await self.enter(self.invitations[0]["ticket"])
        self.assertEqual(reply, dict(seat=0))
        reply, playing, player = await self.enter(self.invitations[1]["ticket"])
        self.assertEqual(reply, dict(seat=1))
        player.write(b"join\n")
        self.assertEqual(await playing.readline(), b"join\n")
        self.assertEqual((await self.enter(self.invitations[0]["ticket"]))[0], dict(busy=True))
        try:
            self.assertFalse(await asyncio.wait_for(idle.read(), 5))
        except (ConnectionError, ssl.SSLError):
            pass
        self.assertEqual((await self.enter(self.invitations[0]["ticket"]))[0], dict(seat=0))
        # The state of a player with many units and cities is one long line.
        player.write(b"x" * 300_000 + b"\n")
        self.assertEqual(len(await playing.readuntil(b"\n")), 300_001)
        self.assertEqual((await self.enter(self.invitations[1]["ticket"]))[0], dict(busy=True))

    def test_addresses(self):
        for value, expected in (("Example.org", ("example.org", "DNS")), ("192.0.2.1", ("192.0.2.1", "IP")),
                                ("::ffff:192.0.2.1", ("192.0.2.1", "IP"))):
            self.assertEqual(seats.endpoint(value), expected)
        for value in ("", "0.0.0.0", "a b", "http://example.org", "224.0.0.1", "300.1.1.1", "-a.org"):
            with self.assertRaises(ValueError, msg=value):
                seats.endpoint(value)


if __name__ == "__main__":
    logging.getLogger("asyncio").setLevel(logging.ERROR)  # It reports each slow step.
    unittest.main()
