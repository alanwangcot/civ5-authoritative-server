# Copyright (c) 2026 Alan Wang
"""Make the opening save of a match from its match.json. match.py runs this for each new map.

    python3 new_map.py FOLDER
"""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from core import GameCore, build_id
from game_setup import database, new_game


def expect(condition, *details):
    if not condition:
        raise RuntimeError(f"The new game is not as requested: {details}")


def create(settings, run):
    """Return the opening save. RUN is an empty folder for the two game cores."""
    with database() as db:
        spec = new_game(db, settings)
    (run / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    # The game host turns every victory back on after it reads its settings.
    victories = "".join(f"Game.SetVictoryValid({v['id']}, {str(v['enabled']).lower()})\n" for v in spec["victories"].values())
    with GameCore(run / "new", "newgame", run / "spec.json", extra=victories) as game:
        # A later starting era begins on a later turn.
        first = game.send("match state")["turn"]
        for _ in range(2000):
            players = game.send("match view setup")
            if players:
                break
            expect(game.send("match state")["turn"] == first, "the city-states took more than one turn")
        else:
            raise RuntimeError("The city-states' first turn did not finish")
        for wanted, player in zip(settings["players"], players, strict=True):
            expect(player["human"] and player["active"] and player["simultaneous"], player)
            expect((player["civ"], player["difficulty"]) == (wanted["civ"], settings["difficulty"]), wanted, player)
        limit = game.send("match view limit") if settings["maxTurns"] else None
        if limit:
            expect(limit["turns"] == settings["maxTurns"] >= limit["minimum"], limit)
            expect(limit["time"] >= 0 and not limit["elapsed"], limit)
        start = game.send("state")
        expect(start["net"] and start["build"] == build_id(), start)
        save = game.send("save")
    # Load it as the match does, before anyone relies on it.
    with GameCore(run / "check", "loadgame", save, settings=dict(MATCH_NETWORK_GAME="1", MATCH_SEAT="server")) as game:
        expect(game.send("state") == start, "it loads differently")
        expect(game.send("match view setup") == players, "its players load differently")
        expect(not limit or game.send("match view limit") == limit, "its turn limit loads differently")
        for seat in range(len(players)):
            view = game.send(f"match view {seat}")
            expect(view["seat"] == seat and not view["city"] and view["player"]["active"], seat)
    return save.read_bytes()


if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve(strict=True)
    with TemporaryDirectory(prefix="civ5-map-") as tmp:
        data = create(json.loads((folder / "match.json").read_text(encoding="utf-8")), Path(tmp))
    partial = folder / "opening.partial"
    partial.write_bytes(data)
    partial.replace(folder / "Opening.Civ5Save")
    print("The new map is ready", flush=True)
