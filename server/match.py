#!/usr/bin/env python3
# Copyright (c) 2026 Alan Wang
"""Create and run a Civilization V match on this computer.

    python3 server/match.py create matches/friday --address play.example.org --player Ann=egypt --player Bob
    python3 server/match.py run matches/friday

The first command writes one invitation for each player. The second runs the
match to its end. After a crash or a reboot the same command goes on where it
stopped.
"""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from time import monotonic

from core import build_id
import game_setup
import seats

SERVER = Path(__file__).resolve().parent
PORT = 17300
MOST = 8  # Players
ATTEMPTS = 3  # A lost game core or coordinator goes on from the journal,
RECENT = 900  # this often in so many seconds.
WORLDS = {2: "WORLDSIZE_DUEL", 4: "WORLDSIZE_TINY", 6: "WORLDSIZE_SMALL", 8: "WORLDSIZE_STANDARD"}


def timer(text):
    if text == "auto":
        return text
    seconds = 0 if text == "off" else int(text)
    if seconds and not 5 <= seconds <= 3600:
        raise ValueError
    return seconds


def number(low, high):
    def parse(text):
        value = int(text)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"use a number from {low} to {high}")
        return value
    return parse


def read_settings(args, db):
    """match.json for these arguments, with every name as the game writes it."""
    players = []
    for text in args.player:
        name, _, civ = text.partition("=")
        name = name.strip()
        if not 0 < len(name) <= 32 or not name.isprintable():
            raise ValueError("Each player needs a name of up to 32 characters")
        players.append(dict(name=name, civ=game_setup.full_name(db, "civ", civ) if civ else None))
    if not 2 <= len(players) <= MOST:
        raise ValueError(f"A match has 2 to {MOST} players")
    civs = [player["civ"] for player in players if player["civ"]]
    for player, civ in zip([p for p in players if not p["civ"]], game_setup.random_civs(db, len(players) - len(civs), civs)):
        player["civ"] = civ  # A remake keeps it.
    chosen = game_setup.map_script(db, args.map)
    known, options = game_setup.map_options(db, chosen), {}
    for text in args.map_option:
        option, _, value = text.partition("=")
        if not (option.isdecimal() and value.isdecimal() and int(value) in known.get(int(option), (None, {}))[1]):
            raise ValueError(f"{chosen} has no option {text!r}. See: match.py names {chosen}")
        options[str(int(option))] = int(value)
    victories = [game_setup.full_name(db, "victories", name) for name in args.victory or game_setup.names(db, "victories")]
    if args.max_turns and "VICTORY_TIME" not in victories:
        raise ValueError("--max-turns needs --victory time")
    return dict(
        address=seats.endpoint(args.address)[0], port=args.port, listen=args.listen, players=players, map=chosen,
        mapOptions=options, world=game_setup.full_name(db, "world", args.world) if args.world else
        next(world for most, world in WORLDS.items() if len(players) <= most),
        speed=game_setup.full_name(db, "speed", args.speed), era=game_setup.full_name(db, "era", args.era),
        difficulty=game_setup.full_name(db, "difficulty", args.difficulty), cityStates=args.city_states,
        rules=[game_setup.full_name(db, "rules", name) for name in args.rule], victories=victories,
        maxTurns=args.max_turns, timer=args.timer, wait=args.wait, remakeBefore=args.remake_before)


def create(args):
    with game_setup.database() as db:
        settings = read_settings(args, db)
    folder = args.folder
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise ValueError(f"{folder} is not empty")
    os.chmod(folder, 0o700)
    paths = seats.invite(folder, settings, build_id())
    (folder / "match.json").write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("Send each player their own invitation:")
    for player, path in zip(settings["players"], paths):
        print(f"  {player['name']}: {path}")
    print(f"Then open TCP port {settings['port']} and run: python3 {sys.argv[0]} run {folder}")


def names(args):
    """List what the settings can be."""
    with game_setup.database() as db, game_setup.database("Localization-Merged.db") as words:
        def text(key):
            row = words.execute("SELECT Text FROM Language_en_US WHERE Tag=?", (key,)).fetchone()
            return row[0] if row else key
        if args.map:
            chosen = game_setup.map_script(db, args.map)
            for option, (key, values) in game_setup.map_options(db, chosen).items():
                print(f"{text(key)}:", ", ".join(f"{option}={value} {text(label)}" for value, label in values.items()))
            return
        for kind in game_setup.TABLES:
            print(f"{kind}: {', '.join(game_setup.names(db, kind)).lower()}")
        print("map:", ", ".join(sorted(game_setup.maps(db))))


def outcome(folder):
    """How the match in this folder ended, or None if it goes on."""
    journal = folder / "journal.sqlite"
    if not journal.exists():
        return None
    log = sqlite3.connect(journal)
    try:
        row = log.execute("SELECT value FROM rules WHERE name='over'").fetchone()
    except sqlite3.OperationalError:  # It stopped before the match began.
        row = None
    finally:
        log.close()
    return json.loads(row[0]) if row else None


def put_away(folder):
    """Keep the map that the players left, and make room for the next one."""
    old = folder / "maps" / str(1 + len(list(folder.glob("maps/*/journal.sqlite"))))
    old.mkdir(parents=True, exist_ok=True)
    # The journal goes last, so an interrupted move is completed on the next start.
    for name in ("Opening.Civ5Save", "journal.sqlite"):
        if (folder / name).exists():
            (folder / name).replace(old / name)


def run(args):
    folder = args.folder.resolve(strict=True)
    if not (folder / "match.json").exists():
        raise ValueError(f"There is no match in {folder}")
    env = dict(os.environ)
    if os.name != "nt":
        # All matches share one Wine folder. They need no screen, .NET or browser.
        env.update(WINEDEBUG="-all", WINEDLLOVERRIDES="mscoree,mshtml=")
        env.setdefault("WINEPREFIX", str(SERVER.parent / "build/wine"))
        env.pop("DISPLAY", None)
        if not (Path(env["WINEPREFIX"]) / "system.reg").exists():
            Path(env["WINEPREFIX"]).mkdir(parents=True, exist_ok=True)
            subprocess.run(["wineboot", "--init"], env=env, check=True, timeout=180,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def python(script):
        return subprocess.run([sys.executable, "-B", "-u", SERVER / script, folder], env=env, cwd=folder).returncode

    failures = []
    while len(failures) < ATTEMPTS:
        over = outcome(folder)
        if over and over["reason"] == "remake":
            put_away(folder)
        elif over:
            print("This match has ended:", json.dumps(over), flush=True)
            return 0
        made = (folder / "Opening.Civ5Save").exists()
        code = python("coordinator.py" if made else "new_map.py")
        if code:
            failures = [at for at in failures if monotonic() - at < RECENT] + [monotonic()]
            print(f"The {'match' if made else 'new map'} stopped with {code}, "
                  f"{len(failures)} of {ATTEMPTS} in a short time", flush=True)
    return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)
    new = commands.add_parser("create", help="make a match and its invitations")
    new.set_defaults(run=create)
    new.add_argument("folder", type=Path, help="a new folder for the match. Keep it private.")
    new.add_argument("--address", required=True, help="this computer's host name or IP address, as the players reach it")
    new.add_argument("--port", type=number(1, 65535), default=PORT, help="TCP port (default: %(default)s)")
    new.add_argument("--listen", default="0.0.0.0", help='local address to listen on. Use "::" for IPv6. (default: %(default)s)')
    new.add_argument("--player", action="append", required=True, metavar="NAME[=CIV]",
                     help="once for each player. Without a civilization the player gets a random one.")
    new.add_argument("--map", default="Pangaea", help="(default: %(default)s)")
    new.add_argument("--map-option", action="append", default=[], metavar="OPTION=VALUE", help="see: match.py names MAP")
    new.add_argument("--world", help="map size. The default follows the number of players.")
    new.add_argument("--speed", default="quick", help="(default: %(default)s)")
    new.add_argument("--era", default="ancient", help="starting era (default: %(default)s)")
    new.add_argument("--difficulty", default="prince", help="for every player (default: %(default)s)")
    new.add_argument("--city-states", type=number(0, 41), help="the default follows the map size")
    new.add_argument("--rule", action="append", default=[], help="a game option such as no_barbarians, once for each")
    new.add_argument("--victory", action="append", help="allow only these, once for each. The default is all.")
    new.add_argument("--max-turns", type=number(0, 1000), default=0, help="for a time victory")
    new.add_argument("--timer", type=timer, default="auto", metavar="auto|off|SECONDS", help="turn timer (default: Civ V's own length)")
    new.add_argument("--wait", type=number(0, 3600), default=120,
                     help="seconds to wait for a player who drops out, before Civ V plays for them (default: %(default)s)")
    new.add_argument("--remake-before", type=number(1, 1000), default=20, metavar="TURNS",
                     help="/remake works in this many first turns (default: %(default)s)")
    go = commands.add_parser("run", help="run a match, or go on with it")
    go.set_defaults(run=run)
    go.add_argument("folder", type=Path)
    known = commands.add_parser("names", help="list the maps, civilizations and other names for the settings")
    known.set_defaults(run=names)
    known.add_argument("map", nargs="?", help="list this map's options")
    args = parser.parse_args()
    try:
        return args.run(args)
    except (ValueError, FileNotFoundError) as error:
        parser.exit(2, f"{error}\n")
    except KeyboardInterrupt:
        print("Stopped. Run the same command to go on.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
