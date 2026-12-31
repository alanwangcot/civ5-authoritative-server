# How it works

## The idea

Civ V's own multiplayer has a host, and every player's game calculates everything itself. If two games disagree, everyone has to load the match again.

Here one more copy of the game core runs on a server, and it alone decides. Each player's Civ V is technically a single-player game that has loaded a save with several human players. A changed game DLL stops every order at the point where the game would send it to other players. It passes the order to the server instead, and carries out only what the server confirms.

```
 Civ V with the changed DLL            Civ5Match.exe                      server
 ┌───────────────────────────┐  UDP   ┌──────────────┐  TLS over TCP  ┌──────────────────────┐
 │ click → held              │ ─────> │ GameLink     │ ─────────────> │ coordinator.py       │
 │ confirmed order → applied │ <───── │              │ <───────────── │  ├ journal.sqlite    │
 └───────────────────────────┘ local  └──────────────┘                │  └ game core (Wine)  │
                                                                      └──────────────────────┘
```

Everything travels as short text orders, such as `match found 0 8192 14 22` (player 0's settler 8192 founds a city at 14, 22). Each game has the same rules and the same random numbers, so the same orders in the same sequence give the same result.

## From a click to its result

1. The DLL holds the click and stamps it with the time. The client translates that into the server's clock.
2. The server checks the shape of the request ([orders.py](../server/orders.py)). The seat comes from the connection and never from the request.
3. The server's game core carries the order out by Civ V's rules, or refuses it.
4. The server writes the order into the journal, gives it the next number and sends it to every player.
5. Each DLL carries it out through the same function as a click in the normal game.

### Moves, attacks and other races

For orders that can take something away from another player, a head start of a few milliseconds would decide wars. So the server collects them in windows of 20 ms ([windows.py](../server/windows.py)):

- A click belongs to the window it was *made* in, wherever the player lives.
- The server waits 100 ms after the middle of the window for all clicks to arrive.
- It draws lots among the players in it. They act one after the other, each on the board that the one before left behind.
- Every game shows the result 200 ms after the click.

This covers moves, attacks, beliefs, religions, ideologies, border tiles, congress proposals, faith units and spaceship parts. A click from further away than 100 ms joins the next open window. One that took more than a second is refused.

### End Turn

- Each player's End Turn is an order too. As in Civ V, any further order takes it back while someone else is still playing.
- The last End Turn is held until every game has reported that it agrees with the server. Then the server's game core plays the computer players' turn, and every game repeats it.
- The next turn opens for everyone at the same announced moment, once every game is ready.

## Keeping the games the same

After every order each game reports what its own player can see: units, cities, gold, research, faith, visible enemies and the state of the random numbers. The server compares this with its own game ([repair.py](../server/repair.py)).

| Difference | What happens |
|---|---|
| None | Nothing |
| A plain amount: movement points, health, gold, food, production, research, culture, faith, experience, one random number too many | The server sends the right value. The DLL writes it only if the unit or city is still as reported. The next report must agree. |
| Anything else | That player's game loads the match again. The others play on. More than four times in ten minutes ends the attempts. |

The report also has a checksum over the whole game: map, units, cities and players. A difference that the player cannot see only appears in the server's log, because telling them would give away hidden information.

A player's DLL never decides anything, so a changed one can at most show its owner a wrong picture. It does hold the whole game, though. See [the limits](limits.md#cheating).

## The journal and restarts

`journal.sqlite` in the match folder holds the match:

| Table | |
|---|---|
| `saved_match` | The match's ID, the DLL build, the opening save and the first turn |
| `orders` | Every confirmed order with its number, turn and the random numbers before it |
| `checkpoint` | One save, renewed every ten turns |
| `pending_window`, `pending_completion` | Clicks or an End Turn that the server was working on |
| `elimination` | When each player lost |
| `failed_order` | Orders that the game core crashed on. They are refused from then on. |
| `rules`, `stand_in` | Pause, clock, result, and turns that the server ended for someone |

After a crash `match.py` starts the server again. It loads the checkpoint, repeats the orders after it and lets the players' running games connect again. They ask for whatever they missed, so nobody has to load anything.

If the game core fails during an order, the server cannot know what it did. It stops the core, notes the order as failed, and starts again without it.

## Players who are gone

[rules.py](../server/rules.py) decides about time:

- A connection that is back within five seconds goes unnoticed.
- After that the match pauses, for two minutes unless you chose another time. Anyone can end the wait with `/unpause`.
- Then Civ V's own Deity AI plays for the absent player, from the next turn on ([Regency.cpp](../dll/Regency.cpp)). Wars and deals between people wait for the people.
- When the player comes back, their game loads the match as it is now. They play again from the next turn.
- A game that hangs for 30 seconds counts as gone.
- When the turn timer runs out, each game finishes its units' queued routes and ends the turn. The server does so for a game that does not answer.

## A remake

After a successful `/remake` the server ends the match and makes a new map with the same players and settings. The old match moves to `maps/1` and so on. The players' games stay open: the client loads the new opening from within the running game, with the same invitation.

## The match in the game

The client and the game's Lua scripts talk through one of Civ V's own user data files ([GameData.cs](../client/GameData.cs), [MatchScreen.lua](../ui/MatchScreen.lua)), because Civ V's menu has no network functions for mods. The client tells the script which save to load. In a running game it only reads whether the player is back in the menu.

The DLL finds its seat through a small block of shared memory with the name `Local\Civ5Match.Seat.` and Civ V's process number. It takes the seat only if the save's own mark fits.
