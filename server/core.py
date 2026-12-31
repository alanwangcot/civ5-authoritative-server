# Copyright (c) 2026 Alan Wang
"""One Brave New World game core in its own process, driven by text requests.

The server runs one for the whole match. The tests also run one for each
player. On Linux the process runs under Wine.
"""
import json
import os
from pathlib import Path
import subprocess
from threading import Thread
from time import perf_counter, sleep

SERVER = Path(__file__).resolve().parent
ROOT = SERVER.parent
HOST = ROOT / "build/host"  # From host/build_host.py
DLL = ROOT / "build/dll/CvGameCore_Expansion2.dll"  # From dll/build.py
HANGS = 120  # Seconds. A whole turn of the computer players takes a few.

# Each line of choice_fields.txt names a DLL tag, an order, its name in the
# game core and its integers. The connection always supplies the seat.
CHOICES = [line.split() for line in (SERVER / "choice_fields.txt").read_text(encoding="ascii").splitlines()]


def build_id():
    return (DLL.parent / "build-id.txt").read_text(encoding="ascii").strip()


def script():
    """The Lua that answers requests inside the game core."""
    names = ", ".join(f'{action} = "{name}"' for _, action, name, *_ in CHOICES if name != "-")
    parts = [f"local fixedOrders = {{{names}}}\n"]
    parts += [(SERVER / "lua" / name).read_text(encoding="utf-8") for name in ("state.lua", "match.lua")]
    return "\n".join(parts)


def _path(path):
    return str(path) if os.name == "nt" else f"Z:{path}"


def command(run, *mode):
    """The host's command line. MODE is "newgame", SPEC or "loadgame", SAVE."""
    kind, file = mode
    host = [HOST / "civ5headless.exe"] if os.name == "nt" else ["wine", HOST / "civ5headless.exe"]
    return [*host, kind, "--spec" if kind == "newgame" else "--load", _path(file),
            "--out", _path(run), "--dll", _path(DLL), "--db", _path(HOST / "Civ5DebugDatabase.db"),
            "--loc-db", _path(HOST / "Localization-Merged.db"), "--game-dir", _path(HOST / "game"),
            "--profiles", _path(HOST / "profiles"), "--turns", "1", "--no-mods", "--game-log-flags", "0",
            "--no-dumps", "--no-save-final"]


class GameCore:
    busy = 0  # Milliseconds spent on all requests, also by a copy that this one replaced
    asked = None  # Since when it has been working on a request

    def __init__(self, run, *mode, settings=None, extra=""):
        """Start in the folder RUN. EXTRA is more Lua for this copy."""
        self.run = Path(run).resolve()
        self.run.mkdir(parents=True, exist_ok=True)
        (self.run / "worker.lua").write_text(script() + "\n" + extra, encoding="utf-8")
        env = dict(os.environ, MATCH_CORE="1", **(settings or {}))
        if os.name == "nt":  # Keep the player's own Civ V folders out of it.
            env.update({name: str(self.run) for name in ("TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE")})
        self.p = subprocess.Popen([str(part) for part in command(self.run, *mode)], env=env, cwd=self.run,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.log = (self.run / "session.txt").open("wb")
        Thread(target=self.watch, daemon=True).start()

    def watch(self):
        """A game core that hangs would stop everyone for good. Without it, the match restarts from the journal."""
        while self.p.poll() is None:
            sleep(5)
            asked = self.asked
            if asked is not None and perf_counter() - asked > HANGS:
                print(f"Game core {self.p.pid} hangs, stopping it", flush=True)
                self.p.kill()

    def send(self, text):
        """The answer to one request, or False if the game core refused the order."""
        self.asked = perf_counter()
        try:
            return self._send(text)
        finally:
            GameCore.busy += 1000 * (perf_counter() - self.asked)
            self.asked = None

    def _send(self, text):
        self.p.stdin.write(text.encode("ascii") + b"\n")
        self.p.stdin.flush()
        for line in self.p.stdout:
            self.log.write(line if len(line) < 50000 else line[:2000] + b"...\n")
            self.log.flush()
            if line.startswith(b"REPLY "):
                if line.strip() == b"REPLY saved":
                    return self.run / "saves/Server.Civ5Save"
                return json.loads(line[6:])
            if line.startswith(b"ERROR "):
                raise RuntimeError(line.decode(errors="replace").strip())
        raise RuntimeError(f"The game core exited with {self.p.wait()}. See {self.log.name}")

    def human_phase(self, state, turn):
        """Whether this turn is open for the players, and nothing else is running."""
        if state["turn"] != turn:
            return False
        if "regencyReady" in state:
            return state["regencyReady"]
        if all(state["active"]):
            return True
        # Some humans can be inactive while the game processes the turn.
        # Accept that only for players who have been eliminated.
        return any(state["active"]) and state["active"] == self.send("match view alive")

    def next_turn(self, order, turn):
        """Carry out the order that ends TURN and wait for the next one. Return the result if the game is over."""
        if self.send(order) is False:
            raise RuntimeError(f"Refused {order}")
        automated = False
        for _ in range(2000):
            state = self.send("match state")
            if state["turn"] > turn + 1:
                raise RuntimeError(f"Skipped turn {turn + 1}")
            # The game can declare a winner before it applies city production,
            # treasury and research. Compare only the settled human phase.
            if self.human_phase(state, turn + 1):
                # Automated units move one update after the turn opens. The
                # saved opening and every player's view must include those moves.
                automated = automated or state.get("automating", False)
                if state.get("result") or not automated or not self.send("match view units busy"):
                    return state.get("result")
        raise RuntimeError(f"Turn {turn} did not end")

    def __enter__(self):
        return self

    def __exit__(self, kind, value, trace):
        try:
            if self.p.poll() is None:
                try:
                    self.log.write(self.p.communicate(b"close\n", timeout=20)[0])
                except (OSError, subprocess.TimeoutExpired):
                    self.p.kill()
                    self.p.wait()
        finally:
            self.log.close()
        # Each process copies the game's databases into its folder.
        for file in (self.run / "db").glob("*.db"):
            file.unlink()
        if kind is None and self.p.returncode:
            raise RuntimeError(f"The game core failed with {self.p.returncode}. See {self.log.name}")
