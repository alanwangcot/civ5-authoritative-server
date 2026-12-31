# Copyright (c) 2026 Alan Wang
"""What players can type in the game's chat, such as /pause.

To add a command, write a function here with @command and its names:

    @command("roll", "骰子")
    def roll(rules, seat, text):
        rules.notice("roll", seat, randint(1, 6))

SEAT is who typed it and TEXT the rest of the line. RULES is the MatchRules of
this match. Then give the notice "roll" its words in ui/Notices.lua and add
/roll to the "help" notice there. docs/commands.md has a longer example with a
vote.
"""

COMMANDS = {}


def command(*names):
    def register(function):
        COMMANDS.update(dict.fromkeys(names, function))
        return function
    return register


def find(line):
    """The function and the text for a chat line, or None for ordinary chat."""
    # A Chinese keyboard can type the full-width slash.
    if line[0] not in "/／":
        return None
    name, _, text = line[1:].strip().partition(" ")
    return COMMANDS.get(name.lower(), unknown), text.strip()


def unknown(rules, seat, text):
    rules.notice("unknown", seats=[seat])


@command("help", "帮助", "幫助")
def help(rules, seat, text):
    rules.notice("help", seats=[seat])


@command("pause", "暂停", "暫停")
def pause(rules, seat, text):
    set_pause(rules, seat, True)


@command("unpause", "resume", "继续", "繼續")
def unpause(rules, seat, text):
    # This also stops waiting for a player who has gone.
    if rules.missing:
        rules.skipped |= rules.missing
        rules.missing = set()
        rules.paused = True
    set_pause(rules, seat, False)


def set_pause(rules, seat, paused):
    if rules.paused != paused:
        rules.paused = paused
        rules.save("paused", paused)
        rules.expired_at = 0  # A pause does not use up the closing grace.
        rules.run_clock()
        rules.publish()
    rules.notice("pause" if paused else "unpause", seat)


@command("who", "状态", "狀態")
def who(rules, seat, text):
    m = rules.match

    def doing(i):
        return ("computer" if rules.regents and rules.regents[i] else "away" if i not in rules.present() else
                "loading" if i not in m.joined else "done" if i in m.completed else "playing")
    rules.notice("who", ",".join(f"{i}:{doing(i)}" for i in sorted(m.living)), seats=[seat])


@command("yes", "y", "同意")
def yes(rules, seat, text):
    rules.cast(seat, True)


@command("no", "n", "反对", "反對")
def no(rules, seat, text):
    rules.cast(seat, False)


@command("remake", "重开", "重開")
def remake(rules, seat, text):
    """Everyone keeps their civilization and gets a new map."""
    limit = rules.remake_before
    if rules.match.turn >= rules.match.first + limit:
        rules.notice("late", rules.match.first + limit, seats=[seat])
    else:
        rules.ask("remake", seat, lambda: rules.end("remake"))
