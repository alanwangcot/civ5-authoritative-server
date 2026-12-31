# Copyright (c) 2026 Alan Wang
"""Who acts first when players click at nearly the same time.

All times are the server's clock in ms. A click belongs to the 20 ms window it
was made in, wherever its player lives. The server waits HALF for the clicks
of a window to arrive and draws lots among them. The result then has as long
to travel back, so everyone sees it TARGET after the click.
"""

WINDOW = 20
TARGET = 200
HALF = TARGET // 2
# The longest a click may take to reach the server. An older one was held up by a lost connection.
TRAVEL = 1000


def midpoint(stamp):
    return stamp // WINDOW * WINDOW + WINDOW // 2


def admit(stamp, now):
    """A click from a distant player may miss its window. It joins the earliest one still open."""
    return max(stamp, now - HALF + WINDOW // 2) if now - TRAVEL <= stamp else stamp


def order(arrivals, draw):
    """Sort (received, player, stamp) into (player, window midpoint), first the first to act."""
    groups = {}
    for received, player, stamp in sorted(arrivals):
        center = midpoint(stamp)
        if stamp <= received <= center + HALF:
            groups.setdefault(center, set()).add(player)
    result = []
    for center, players in sorted(groups.items()):
        tickets = sorted(players)
        draw.shuffle(tickets)
        result.extend((player, center) for player in tickets)
    return result
