# Copyright (c) 2026 Alan Wang
"""Turn a match's settings into the new-game file that the game host reads.

Every name is looked up in the game's own database, so a wrong one is reported
when the match is created.
"""
from contextlib import closing
from pathlib import PureWindowsPath
import secrets
import sqlite3

from core import HOST

SLOTS = 22
SEEDS = 2**31 - 1
# What each setting names: a table in the game's database and the start of its names there
TABLES = dict(civ=("Civilizations", "CIVILIZATION_"), world=("Worlds", "WORLDSIZE_"), speed=("GameSpeeds", "GAMESPEED_"),
              era=("Eras", "ERA_"), difficulty=("HandicapInfos", "HANDICAP_"), rules=("GameOptions", "GAMEOPTION_"),
              victories=("Victories", "VICTORY_"))
# The match server needs these as they are.
FIXED = {"GAMEOPTION_SIMULTANEOUS_TURNS", "GAMEOPTION_DYNAMIC_TURNS", "GAMEOPTION_PITBOSS", "GAMEOPTION_LOCK_MODS",
         "GAMEOPTION_END_TURN_TIMER_ENABLED", "GAMEOPTION_QUICK_COMBAT", "GAMEOPTION_QUICK_MOVEMENT",
         "GAMEOPTION_NEW_RANDOM_SEED", "GAMEOPTION_NO_TUTORIAL",
         "GAMEOPTION_POLICY_SAVING"}  # A turn may end while a policy is still to be chosen.


def database(name="Civ5DebugDatabase.db"):
    return closing(sqlite3.connect((HOST / name).as_uri() + "?mode=ro", uri=True))


def names(db, kind):
    """Every name for this setting, without the part they all share."""
    table, prefix = TABLES[kind]
    where = " WHERE Playable=1" if kind == "civ" else ""
    known = [name.removeprefix(prefix) for name, in db.execute(f"SELECT Type FROM {table}{where} ORDER BY ID")]
    return [name for name in known if prefix + name not in FIXED and name != "AI_DEFAULT"]


def full_name(db, kind, text):
    """The game's own name for what someone typed, such as CIVILIZATION_EGYPT for "egypt"."""
    prefix = TABLES[kind][1]
    name = text.strip().upper().replace(" ", "_").removeprefix(prefix)
    known = names(db, kind)
    if name not in known:
        raise ValueError(f"There is no {kind} called {text!r}. Choose from: {', '.join(known).lower()}")
    return prefix + name


def maps(db):
    """Civ V's map scripts by their file name."""
    return {PureWindowsPath(file).stem: file for file, in db.execute(
        "SELECT FileName FROM MapScripts WHERE SupportsMultiplayer=1 AND Hidden=0 ORDER BY FileName DESC")}


def map_script(db, text):
    known = maps(db)
    for name in known:
        if name.lower() == text.lower():
            return name
    raise ValueError(f"There is no map called {text!r}. Choose from: {', '.join(sorted(known))}")


def map_options(db, name):
    """A map's options as {ID: (name, {value: name})}, with the game's text keys."""
    file, result = maps(db)[name], {}
    for number, key, value, label in db.execute(
            "SELECT o.OptionID, o.Name, v.Value, v.Name FROM MapScriptOptions o JOIN MapScriptOptionPossibleValues v"
            " ON v.FileName = o.FileName AND v.OptionID = o.OptionID WHERE o.FileName=? ORDER BY o.OptionID, v.Value", (file,)):
        result.setdefault(int(number), (key, {}))[1][int(value)] = label
    return result


def random_civs(db, count, taken):
    choices = [name for name in names(db, "civ") if "CIVILIZATION_" + name not in taken]
    return ["CIVILIZATION_" + name for name in secrets.SystemRandom().sample(choices, count)]


def new_game(db, settings):
    """The complete new-game file for match.json. Each call makes a different map."""
    def named(kind, name):
        table = TABLES[kind][0]
        return dict(type=name, id=db.execute(f"SELECT ID FROM {table} WHERE Type=?", (name,)).fetchone()[0])

    world, options = named("world", settings["world"]), map_options(db, settings["map"])
    states, = db.execute("SELECT DefaultMinorCivs FROM Worlds WHERE ID=?", (world["id"],)).fetchone()
    slots = [dict(slot=i, status="closed", civ="random", civId=-1, team=i) for i in range(SLOTS)]
    for slot, player in zip(slots, settings["players"]):
        slot.update(status="taken", civ=player["civ"], civId=named("civ", player["civ"])["id"])
    rules = {name: dict(named("rules", name), value=1) for name in settings["rules"]}
    # The match server handles one turn for everyone at a time.
    rules["GAMEOPTION_SIMULTANEOUS_TURNS"] = dict(value=1)
    victories = {name: dict(id=number, enabled=name in settings["victories"])
                 for number, name in db.execute("SELECT ID, Type FROM Victories ORDER BY ID")}
    return dict(
        specVersion=1, seeds={name: secrets.randbelow(SEEDS) + 1 for name in ("map", "sync")},
        map=dict(kind="script", file=maps(db)[settings["map"]],
                 options={number: dict(name=options[int(number)][0], value=value)
                          for number, value in settings["mapOptions"].items()}),
        worldSize=world, majors=len(settings["players"]), slots=slots, gameOptions=rules, victories=victories,
        cityStates=states if settings["cityStates"] is None else settings["cityStates"], maxTurns=settings["maxTurns"],
        **{kind: named(kind, settings[kind]) for kind in ("speed", "era", "difficulty")})
