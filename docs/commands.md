# Chat commands

| Command | |
|---|---|
| `/pause`, `/unpause` | Stops the match and its clock. Everyone may use both. `/unpause` also ends the wait for a player who has gone. |
| `/remake` | Starts a vote for a new map with the same players. It works in the first 20 turns, or as many as you set with `--remake-before`. |
| `/yes`, `/no` | Answers the running vote. There are buttons at the top of the screen too. |
| `/who` | Says what everyone is doing. |
| `/help` | Lists the commands. |

They also work with the full-width slash `／` and with Chinese names, such as `/暂停` and `/重开`.

A vote passes when more than half of the connected players agree, but never with fewer than two. It ends after 30 seconds. The match goes on meanwhile.

## Adding your own

Commands are functions in [server/commands.py](../server/commands.py). Players need no new files for the command itself, only for the words that it shows.

### A simple one

```python
from random import randint

@command("roll", "骰子")
def roll(rules, seat, text):
    rules.notice("roll", seat, randint(1, 6))
```

`seat` is who typed it and `text` the rest of the line. `rules.notice` sends a code with values to everyone, or only to some with `seats=[seat]`. Each player reads it in the language of their own game, so the words belong in `matchNotices` in [ui/Notices.lua](../ui/Notices.lua):

```lua
    roll = { "{player1} rolls a {2}.", "{player1}擲出 {2} 點。" },
```

`{2}` is the second value. `{player1}` is the name of the player whose seat the first value holds. Add the command to the text of `help` there too.

### One with a vote

`rules.ask` starts a vote and calls your function once if it passes. This one ends the match without a winner:

```python
@command("draw", "和局")
def draw(rules, seat, text):
    rules.ask("draw", seat, lambda: rules.end("draw"))
```

A vote also needs its question and its result, in `matchVotes`:

```lua
    draw = { { "End the match without a winner?", "the draw" }, { "以和局結束？", "和局" } },
```

`rules.ask` takes two more settings. `group` is the set of seats that may vote, and `least` the smallest number of votes that can pass.

### What a command can use

| | |
|---|---|
| `rules.match.turn`, `.first` | The current turn and the match's first |
| `rules.match.living`, `.joined`, `.completed` | Seats still in the match, connected, and done with this turn |
| `rules.match.names` | The players' names by seat |
| `rules.match.game.send("match view …")` | Reads the server's game. See the views in [match.lua](../server/lua/match.lua). |
| `rules.notice(code, *values, seats=None)` | Sends a message |
| `rules.end(reason, winner=None)` | Ends the match for good |
| `rules.save(name, value)` | Keeps a value over a restart, in the table `rules` |

Commands run between two orders and must not wait for anything. A command must not change the game core directly. Every change to the game has to be an order in the journal, or the players' games would differ from the server. [The protocol](protocol.md#adding-an-order) says how to add one.

[tests/test_rules.py](../tests/test_rules.py) checks that every code has words in both languages. Players install changed words with `ui/install.py`.
