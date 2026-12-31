# Copyright (c) 2026 Alan Wang
"""Turn a player's request into the text of an order, such as "match war 0 1".

The seat always comes from the connection. This file only checks that a request
has the right shape, so nothing else ever reaches the game core or the journal.
The game core then decides whether Civ V's rules allow the order.
"""
from core import CHOICES
from windows import midpoint

BIGGEST = 2147483647
CHOICE_FIELDS = {action: names for _, action, _, *names in CHOICES}
# Some fields use -1 for "none".
MINIMUM = {("workmove", "left"): -1, ("workmove", "right"): -1,  # Empty Great Work slot
           ("workoffer", "work"): -1, ("workoffer", "previous"): -1,
           ("traderoute", "kind"): -1, ("expend", "item"): -1,
           ("unitmission", "target"): -1,  # An action on the unit's own tile
           ("queuemove", "count"): -1}  # Replaces the queue
# Two players can want the same one of these at the same time. They share a
# time window with random priority, like moves.
CONTESTED = {
    "pantheon": ("item",), "reformation": ("item",), "ideology": ("item",),
    "plot": ("city", "x", "y", "cost"), "proposal": ("league", "repeal", "item"),
    "religion": ("religion", "tile", "first", "last"), "enhance": ("religion", "tile", "first", "last"),
    "spread": ("unit", "origin", "target"), "purge": ("unit", "origin", "target"),
    "spaceship": ("unit", "tile", "project", "previous"),
}
RIVALS = {"steal": "target", "workswap": "partner", "denounce": "other"}  # The field that names another player
DEAL_KINDS = ("offer", "accept", "decline", "withdraw", "counter")
CITY = 4  # In Civ V's list of things to trade
NAME_LIMITS = {"city": 15, "unit": 15, "congress": 48}  # Characters, as in Civ V's own windows
RELIGION_NAME = 16
PRODUCTION = ("train", "construct", "create", "maintain")
QUEUE_MODES = ("", "replace", "append", "front", "repeat", "replacerepeat", "appendrepeat", "frontrepeat")
CITIZENS = ("focus", "avoid", "work", "unwork", "reset", "manual", "assign", "remove", "sell", "take", "takefill")

SHAPES = {}  # Order: a function that returns its words, or None for a request that Civ V can't have sent


def shape(*actions):
    def register(function):
        SHAPES.update(dict.fromkeys(actions, function))
        return function
    return register


def whole(*values, low=0):
    return all(type(n) is int and low <= n <= BIGGEST for n in values)


def pair(value):
    return isinstance(value, list) and len(value) == 2 and whole(*value)


def printable(name, limit):
    # A Chinese keyboard also types a wide space.
    return isinstance(name, str) and len(name) <= limit and name.replace("\u3000", " ").isprintable()


def contested(request):
    return all(whole(request.get(name)) for name in CONTESTED[request["action"]])


def write(seat, request):
    """The order's text, or None."""
    action = request["action"]
    names = CHOICE_FIELDS.get(action)
    if names is not None:
        valid = all(whole(request.get(name), low=MINIMUM.get((action, name), 0)) for name in names)
        words = [request[name] for name in names] if valid else None
    else:
        words = SHAPES[action](request)
    return None if words is None else " ".join(map(str, ["match", action, seat, *words]))


@shape("found", "wake")
def unit_at(request):
    if whole(request.get("unit")) and pair(request.get("target")):
        return [request["unit"], *request["target"]]


@shape("skip")
def skip(request):
    if "target" in request:
        return unit_at(request)
    return [request["unit"]] if whole(request.get("unit")) else None


@shape("build", "pillage", "stance")
def work(request):
    if whole(request.get("unit"), request.get("item")) and pair(request.get("target")):
        return [request["unit"], request["item"], *request["target"]]


@shape("produce")
def produce(request):
    city, kind, item, mode = (request.get(name) for name in ("city", "kind", "item", "queue"))
    if whole(city, item) and kind in PRODUCTION and (mode or "") in QUEUE_MODES:
        return [city, kind, item, *[mode] * bool(mode)]


@shape("research")
def research(request):
    item, free, append = request.get("item"), request.get("free", 0), request.get("append", False)
    if whole(item, free) and type(append) is bool and not (append and free):
        return [item, *(["append"] if append else [free] * bool(free))]


@shape("purchase")
def purchase(request):
    fields, faith = [request.get(name) for name in ("city", "kind", "item", "cost")], request.get("faith", False)
    if whole(*fields) and fields[1] in (0, 1) and type(faith) is bool:
        return [*fields, *["faith"] * faith]


@shape("capture")
def capture(request):
    if whole(request.get("city")) and request.get("kind") in ("annex", "puppet", "raze", "liberate"):
        return [request["city"], request["kind"]]


@shape("rename")
def rename(request):
    # A name travels in hexadecimal. The game core checks the characters.
    kind, item, name = (request.get(key) for key in ("kind", "item", "name"))
    if type(kind) is str and kind in NAME_LIMITS and whole(item) and printable(name, NAME_LIMITS[kind]):
        return [kind, item, name.encode().hex() or "-"]


@shape("citizen")
def citizen(request):
    city, kind, item, fill = request.get("city"), request.get("kind"), request.get("item"), request.get("fill", False)
    if whole(city) and whole(item, low=-1) and kind in CITIZENS and type(fill) is bool:
        return [city, kind, item, *["fill"] * fill]


@shape("queue")
def queue(request):
    city, index, other = (request.get(name) for name in ("city", "index", "other"))
    if whole(city, index) and whole(other, low=-1):
        return [city, index, *([] if other == -1 else [other])]


@shape("plot")
def plot(request):
    return [*(request[name] for name in CONTESTED["plot"]), window(request), *["fill"] * (request.get("fill") is True)]


@shape("spread", "purge", "spaceship", "pantheon", "reformation", "ideology", "enhance")
def shared(request):
    return [*(request[name] for name in CONTESTED[request["action"]]), window(request)]


@shape("religion")
def religion(request):
    name = request.get("name", "")
    if printable(name, RELIGION_NAME):
        return [*shared(request), *[name.encode().hex()] * bool(name)]


@shape("proposal")
def proposal(request):
    if request["repeal"] in (0, 1) and whole(request.get("choice"), low=-1):
        return [*(request[name] for name in CONTESTED["proposal"]), request["choice"], window(request)]


@shape("spy")
def spy(request):
    agent, target, city, diplomat = (request.get(name) for name in ("agent", "target", "city", "diplomat"))
    if whole(agent) and whole(target, city, low=-1) and type(diplomat) is bool:
        return [agent, target, city, int(diplomat)]


@shape("ballot")
def ballot(request):
    votes = [request.get(name) for name in ("first", "a", "second", "b")]
    if type(request.get("abstain")) is bool and whole(*votes, low=-BIGGEST):
        return [int(request["abstain"]), *votes]


@shape("prophet")
def prophet(request):
    if whole(request.get("unit"), request.get("tile")) and type(request.get("enhance")) is bool:
        return [request["unit"], request["tile"], *["enhance"] * request["enhance"]]


@shape("deal")
def deal(request):
    # Four integers an item. The game core checks every one of them.
    kind, other, terms = (request.get(name) for name in ("kind", "other", "terms"))
    if (kind in DEAL_KINDS and whole(other) and isinstance(terms, list) and 0 < len(terms) <= 192
            and len(terms) % 4 == 0 and whole(*terms)):
        return [kind, other, *terms]


@shape("greatperson")
def great_person(request):
    if whole(request.get("item"), request.get("remaining")) and type(request.get("maya", False)) is bool:
        return [request["item"], request["remaining"], *["maya"] * request.get("maya", False)]


@shape("policy")
def policy(request):
    kind = request.get("kind")
    values = [request.get(name) for name in (("item", "previous", "tenets") if kind == "switch" else ("item",))]
    if kind in ("branch", "policy", "switch") and whole(*values):
        return [kind, *values]


def window(request):
    return int(midpoint(request["stamp"]))


def resume(turn, seat, order):
    """A queued route that this player's game continues. It carries the turn and the seat itself."""
    # A queued build carries (build ID, -1) instead of coordinates, a new city (-1, -1).
    # A route continued on turn 0 counts as given on turn -1.
    if (isinstance(order, list) and len(order) == 7 and order[:2] == [turn, seat]
            and all(whole(n, low=-1 if i in (3, 4, 5) else 0) for i, n in enumerate(order))):
        return "match resume " + " ".join(map(str, order))


def rival(seat, request, living, seats):
    """Whether an order that names another player names a possible one."""
    key = "other" if request["action"] == "deal" else RIVALS.get(request["action"])
    # A stolen technology outlives the player it came from.
    return key is None or request[key] != seat and request[key] in (range(seats) if key == "target" else living)


def hands_over_city(command):
    # A liberated or traded city can complete domination or cost a player
    # their only city.
    words = command.split()
    return words[-1] == "liberate" or (words[1:4:2] == ["deal", "accept"] and any(int(n) >> 2 == CITY for n in words[5::4]))


# Everything a player's game may send. It sends the last two by itself, so they never take back an End Turn.
OWN_STEPS = {"complete", "resume"}
ACTIONS = CHOICE_FIELDS.keys() | SHAPES.keys() | OWN_STEPS | {"reopen"}
