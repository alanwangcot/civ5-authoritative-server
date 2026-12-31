# Copyright (c) 2026 Alan Wang
"""Play a real match on this computer: the server, and two players' games without a screen.

    python3 tests/live.py talk|war|away|long|client [--windows-python python.exe]

Build the DLL, the host and the client first. Each scenario takes one to two
minutes. They can run at the same time with different --port values. On Linux
give a Windows Python that runs under Wine.
"""
import argparse
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CREATE = {"away": ["--timer", "10", "--wait", "5"], "war": ["--timer", "off", "--rule", "no_barbarians"],
          "talk": ["--timer", "off"], "long": ["--timer", "off"],
          "client": ["--timer", "off"]}


def server(folder, log):
    """Start the server in a group of its own, so that all of it can be killed at once."""
    group = dict(creationflags=subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else dict(start_new_session=True)
    return subprocess.Popen([sys.executable, "-B", "-u", ROOT / "server/match.py", "run", folder], stdout=log, stderr=log, **group)


def kill(process):
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], stdout=subprocess.DEVNULL)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenario", choices=CREATE)
    parser.add_argument("--port", type=int, default=17301)
    parser.add_argument("--windows-python", type=Path, help="needed on Linux only")
    args = parser.parse_args()
    folder = Path(tempfile.mkdtemp(prefix=f"civ5-{args.scenario}-"))
    print(folder, flush=True)
    subprocess.run([sys.executable, "-B", ROOT / "server/match.py", "create", folder, "--address", "127.0.0.1", "--listen", "127.0.0.1",
                    "--port", str(args.port), "--player", "Ann=egypt", "--player", "Bob=rome", *CREATE[args.scenario]],
                   check=True, stdout=subprocess.DEVNULL)
    if os.name == "nt":
        command, place = [sys.executable], str
    else:
        # The players' connections run on .NET, which the server's own Wine processes leave out.
        command, place = ["wine", args.windows_python], lambda path: f"Z:{path}"
    env = dict(os.environ, WINEDEBUG="-all", WINEDLLOVERRIDES="mshtml=;winsqlite3=n")
    with (folder / "server.log").open("w+", encoding="utf-8") as log:
        running = server(folder, log)
        players = subprocess.Popen([*command, "-B", "-u", place(ROOT / "tests/live_players.py"), args.scenario, place(folder)],
                                   env=env, stdout=subprocess.PIPE, text=True, encoding="utf-8")
        try:
            for line in players.stdout:
                print(line, end="", flush=True)
                if line.strip() == "@crash":
                    kill(running)
                    running = server(folder, log)
            code = players.wait()
        finally:
            kill(running)
        log.seek(0)
        output = log.read()
    # Every game must also agree where its own player can't see a difference.
    hidden = [line for line in output.splitlines() if "whole game differs" in line]
    if code or hidden:
        print("--- server ---", output, *hidden, sep="\n")
    return bool(code or hidden)


if __name__ == "__main__":
    sys.exit(main())
