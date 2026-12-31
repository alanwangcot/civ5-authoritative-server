# Copyright (c) 2026 Alan Wang
"""Compare a player's copy of the game with the server's, and find what may be corrected in place.

A player's game reports everything its player can see. A difference in a plain
amount, such as movement points, health or gold, is sent back as a correction.
Anything else makes that game load the server's state.
"""


def gaps(expected, actual, path=""):
    """Every value that differs: where, on the server, in the player's game."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        pairs = [(key, expected.get(key), actual.get(key)) for key in sorted({*expected, *actual})]
    elif isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        pairs = [(i, *pair) for i, pair in enumerate(zip(expected, actual))]
    else:
        return [] if expected == actual else [(path[1:], expected, actual)]
    return [gap for key, a, b in pairs for gap in gaps(a, b, f"{path}.{key}")]


def city_progress(actual, expected):
    # Advancing an order would change the object being repaired. Require
    # the complete queue and every other city value to match first.
    field = "production100"
    if not actual or not expected or dict(actual, production100=expected[field]) != expected:
        return None
    # A unit or building always leaves the other ID at -1. For a project
    # both slots are free, so bind the grant to its ID and the queue length.
    order = ([expected["project"], expected["queue"]] if "project" in expected
             else [expected["unit"], expected["building"]])
    limit = expected["needed"] * 100
    if (expected["queue"] < 1 or max(order) < 0
            or type(actual.get(field)) is not int or not 0 <= actual[field] < limit
            or not 0 <= expected[field] < limit or expected.get("capture") or expected.get("puppet")
            or expected.get("razing")):
        return None
    return [expected["turn"], expected["owner"], expected["id"], *order, actual[field], expected[field]]


def exhausted_step(log, turn, unit, arrivals=None):
    # Only the most recent accepted step for this unit can establish a
    # terrain charge. Check its endpoint against the current SDK view.
    if log is None:
        return False
    rows = log.execute("SELECT sequence, command FROM orders WHERE turn=? AND "
                       "(command LIKE 'match steps %' OR command LIKE 'match resume %') ORDER BY sequence DESC", (turn,))
    for sequence, command in rows:
        fields = list(map(int, command.split()[3:]))
        if command.startswith("match resume "):
            if fields[:2] == [unit["owner"], unit["id"]]:
                return arrivals is not None and arrivals.get(sequence) == (
                    unit["type"], unit["x"], unit["y"], unit["moves"])
            continue
        for i in range(0, len(fields), 11):
            owner, uid, mission, _, _, x, y, left, start_x, start_y, budget = fields[i:i+11]
            if owner == unit["owner"] and uid == unit["id"]:
                # A unit can have more than its maximum left, as when a golden age has just ended.
                return (mission == 0 and budget > 0 and (start_x, start_y) != (x, y)
                        and (x, y, left) == (unit["x"], unit["y"], unit["moves"]))
    return False


def local_differences(seat, turn, actual, expected, log=None, arrivals=None):
    # Validate the entire report before granting even the first write.
    # A different unit, tile, reward, research choice or queue stops the repair.
    changes = []
    player = actual["player"]
    if actual.get("gold100") != expected["gold100"]:
        observed, balance = actual.get("gold100"), expected["gold100"]
        if (type(observed) is not int or not 0 <= observed <= 2147483647
                or balance < 0 or player.get("gold") != observed // 100):
            return None
        changes.append(("treasury", [turn, seat, 0, 0, 0, observed, balance]))
        player = dict(player, gold=balance // 100)

    # Correct only a lost balance or the same missing/duplicate income in
    # both counters. Validate policy IDs, branches, free choices and religious
    # state with the rest of the report before releasing even the first grant.
    for field, threshold in (("culture", "policyCost"), ("faith", "faithThreshold")):
        observed, wanted = actual.get(field), expected.get(field)
        if observed == wanted:
            continue
        key = field + "Earned"
        if key not in expected or threshold not in expected:
            return None
        seen, total, limit = actual.get(key), expected[key], expected[threshold]
        if (type(observed) is not int or type(seen) is not int
                or not 0 <= observed <= seen <= 2147483647 or not 0 <= wanted <= total
                or limit < 0 or (observed >= limit) != (wanted >= limit)
                or field == "culture" and min(seen, total) < expected["previousCulture"]):
            return None
        lost = observed < wanted and seen == total
        if not lost and seen - observed != total - wanted:
            return None
        changes.append((field, [turn, seat, seen, total, limit, observed, wanted]))
        actual = dict(actual, **{field: wanted, key: total})

    # The server builds this list using this seat's sight. A missing unit,
    # changed owner, new position, type, camp or HP limit rules out a grant.
    hostiles = expected["player"]["hostiles"]
    visible = player.get("hostiles")
    if not isinstance(visible, dict) or visible.keys() != hostiles.keys():
        return None
    for key, enemy in hostiles.items():
        seen = visible[key]
        if seen == enemy:
            continue
        if (not isinstance(seen, list) or len(seen) != len(enemy) or seen[:3] != enemy[:3]
                or seen[4:] != enemy[4:] or type(seen[3]) is not int
                or not 0 < seen[3] <= enemy[5] or not 0 < enemy[3] <= enemy[5]):
            return None
        owner, uid = map(int, key.split("-"))
        changes.append(("opponent", [turn, owner, uid, enemy[1], enemy[2], seen[3], enemy[3]]))
    player = dict(player, hostiles=hostiles)
    units = expected["player"]["units"]
    if len(player["units"]) != len(units) or dict(player, units=units) != expected["player"]:
        return None
    for seen, unit in zip(player["units"], units):
        if seen == unit:
            continue
        if seen.get("xp") != unit.get("xp"):
            # Require the same promotion IDs, attack availability and General /
            # Admiral progress in the report. Never grant or consume a level.
            training = expected.get("training", {}).get(str(unit["id"]))
            observed, wanted = seen.get("xp"), unit["xp"]
            if (not training or training["ready"] or training["level"] < 1
                    or type(observed) is not int or not 0 <= observed < training["needed"]
                    or not 0 <= wanted < training["needed"]):
                return None
            changes.append(("experience", [turn, seat, unit["id"], training["level"], training["needed"],
                                           observed, wanted]))
            seen = dict(seen, xp=wanted)
        if (unit["owner"] != seat or unit.get("busy") or not 0 < unit["hp"] <= unit["maxHp"]
                or dict(seen, moves=unit["moves"], hp=unit["hp"]) != unit):
            return None
        target = [turn, seat, unit["id"], unit["x"], unit["y"]]
        for field, low, high in (("moves", 0, max(unit["maxMoves"], unit["moves"])), ("hp", 1, unit["maxHp"])):
            observed, wanted = seen.get(field), unit[field]
            if observed != wanted:
                if type(observed) is not int:
                    return None
                if field == "moves" and min(observed, wanted) < 0:
                    if (not player["active"] or max(observed, wanted) > 0
                            or not exhausted_step(log, turn, unit, arrivals)):
                        return None
                elif not low <= observed <= high or not low <= wanted <= high:
                    return None
                changes.append((field, target + [observed, wanted]))

    if actual.get("enemyCities") != expected.get("enemyCities"):
        visible = actual.get("enemyCities")
        targets = expected.get("enemyCities")
        if not targets or not isinstance(visible, dict) or visible.keys() != targets.keys():
            return None
        for key, city in targets.items():
            seen = visible[key]
            if seen == city:
                continue
            x, y, hp, maximum = city
            if (not isinstance(seen, list) or len(seen) != 4 or seen[:2] != [x, y] or seen[3] != maximum
                    or type(seen[2]) is not int or not 0 < seen[2] <= maximum or not 0 < hp <= maximum):
                return None
            owner, city_id = map(int, key.split("-"))
            changes.append(("cityHp", [turn, owner, city_id, x, y, seen[2], hp]))
        actual = dict(actual, enemyCities=targets)

    queued = expected["researchQueue"]
    if actual.get("researchQueue") != queued:
        seen = actual.get("researchQueue")
        if (not queued or not isinstance(seen, list) or not seen or seen[1:] != queued[1:]
                or not isinstance(seen[0], list) or len(seen[0]) != 2 or expected["freeTechs"]):
            return None
        tech, wanted = queued[0]
        observed, cost, overflow = seen[0][1], expected["cost100"], expected["overflow100"]
        # The player display adds whole overflow beakers. Only the stored
        # hundredths of the same unfinished technology may change.
        if (seen[0][0] != tech or type(observed) is not int or not 0 <= observed < cost
                or not 0 <= wanted < cost or actual.get("progress") != observed // 100 + overflow // 100):
            return None
        changes.append(("research", [turn, seat, tech, cost, overflow, observed, wanted]))
        actual = dict(actual, researchQueue=queued, progress=expected["progress"])

    local = [actual["city"], *actual["otherCities"]]
    cities = [expected["city"], *expected["otherCities"]]
    if (len(local) != len(cities) or dict(actual, player=expected["player"], gold100=expected["gold100"],
                                         city=expected["city"], otherCities=expected["otherCities"]) != expected):
        return None
    for seen, city in zip(local, cities):
        if seen == city:
            continue
        if (not city or not seen or city["owner"] != seat or city["capture"] or city["razing"]):
            return None
        if seen.get("hp") != city["hp"]:
            hp = seen.get("hp")
            if type(hp) is not int or not 0 < hp <= city["maxHp"] or not 0 < city["hp"] <= city["maxHp"]:
                return None
            changes.append(("cityHp", [turn, seat, city["id"], city["x"], city["y"], hp, city["hp"]]))
            seen = dict(seen, hp=city["hp"])
        if seen.get("food100") != city["food100"]:
            food, limit = seen.get("food100"), city["growth"] * 100
            if (type(food) is not int or not 0 <= food < limit or not 0 <= city["food100"] < limit
                    or city["resistance"]):
                return None
            changes.append(("food", [turn, seat, city["id"], city["population"], city["growth"], food, city["food100"]]))
            seen = dict(seen, food100=city["food100"])
        if seen != city:
            progress = city_progress(seen, city)
            if progress is None:
                return None
            changes.append(("city", progress))
    return changes


def next_seed(seed):
    """Civ V's random numbers after one more draw, as in CvRandom."""
    return (1103515245 * seed + 12345) & 0xFFFFFFFF
