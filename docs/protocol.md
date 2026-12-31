# Protocol

This is what the parts say to each other. The code is the reference: [coordinator.py](../server/coordinator.py) and [seats.py](../server/seats.py) on the server, [GameLink.cs](../client/GameLink.cs) and [GameTurnLink.cs](../client/GameTurnLink.cs) in the client, [MissionGate.cpp](../dll/MissionGate.cpp) and [TurnGate.cpp](../dll/TurnGate.cpp) in the game. Client, server and DLL must come from the same version. There is no negotiation between versions.

## Invitation

A `.civ5join` file is JSON:

| Field | |
|---|---|
| `host`, `port` | The server |
| `certificate` | SHA-256 fingerprint of the match's own TLS certificate. The client accepts no other. |
| `ticket` | 64 random hexadecimal digits. They open one seat of one match, as often as needed. |
| `build` | The DLL build that the match runs on |

## Client and server

One TLS 1.2 connection for each player, with one JSON object on each line. The client's first line is `{"ticket": …}`. The answer is `{"seat": 0}`, `{"busy": true}` if the seat is connected already, or `{"denied": true}`.

All times are milliseconds on the server's clock.

### From the client

| `op` | Fields | |
|---|---|---|
| `time` | | Asks for the server's clock. The client uses the fastest of several answers. |
| `enter` | `build` | Asks for the match as it is now. |
| `catchup` | `room`, `build`, `sequence`, `opened`, `selection`, `stamp` | Joins, or comes back after a lost connection. `sequence` is the last order this game has carried out. |
| `ready` | `turn`, `sequence` | This game has finished the computer players' turn and agrees with the server. |
| `submit` | `sequence`, `stamp`, `order` | A move or an attack: `[turn, seat, unit, mission, x, y, flags, shift]`. |
| `order` | `turn`, `action`, … | Any other order. The fields for each action are in [orders.py](../server/orders.py) and [choice_fields.txt](../server/choice_fields.txt). |
| `report` | `sequence`, `observed`, `sample`, `barrier` | What this game's player can see after that order. |
| `rescue` | `sequence`, `cause` | This game cannot go on. |
| `chat` | `text`, `to` | `to` is a seat, or -1 for everyone. |
| `pulse` | `sent` | Answers the presence update. |

### From the server

| Message | |
|---|---|
| `{room, build, sequence, turn, seats, completed, held, seed, names, save}` | Answers `enter`. `save` is the save file in Base64. |
| `{turn, room, build, sequence, recovery, held, barrier, orders}` | Answers `catchup` with every order this game has missed. |
| `{sequence, command, turn, advance, …}` | **A confirmed order.** It may have `applyAt` (when to show it), `before` (the random numbers it starts from), `targets`, `waiting` (seats whose clicks come right after), `eliminated` and `result`. |
| `{rejected, sequence}` | The order was refused. |
| `{stale, sequence}` | The request belongs to an earlier state. The game drops it silently. |
| `{matched}`, `{unhandled}`, or a correction such as `{moves: [turn, seat, unit, x, y, seen, right]}` | Answers `report`. |
| `{turn, sequence, arrived, opens}` | The turn starts at `opens`. |
| `{held, sequence, turn}` | The last End Turn is waiting for every game to report. |
| `{roster: [connected, joined]}` | Who is there, as bit masks, every three seconds. |
| `{timer: [turn, end, length, flags]}` | The turn clock. Flag 1: paused, so `end` is the time left. Flag 2: time is up. |
| `{sender, chat, to}` | Chat. Sender -2 is a [notice](commands.md) of the server and -1 a line that could not be sent. |
| `{reload}` | Load the match again. |
| `{over: {reason, …}}` | The match has ended: `victory`, `eliminated`, `remake`, or `stuck` for this player only. |
| `{incompatible}` | Another match or build, or nothing left to play. |

## Orders

An order in the journal is text: `match`, the action, the seat and the action's fields. [match.lua](../server/lua/match.lua) carries it out in the server's game core. [GameLink.cs](../client/GameLink.cs) turns it into numbers for the DLL. Special ones:

| Order | |
|---|---|
| `match steps WINDOW …` | The result of a move window: eleven numbers for one step, or none if nobody could move. |
| `match cancel` | A window that ended without any order. |
| `match complete SEAT`, `match reopen SEAT` | End Turn, and taking it back. |
| `match advance` | Ends the turn after the last player who was still playing has lost. |
| `match resume …` | A unit goes on along its queued route. |
| `match regent SEAT KIND` | From the next turn on Civ V (1) or the player (0) plays this seat. |

### Adding an order

Most orders are a list of whole numbers. For those, one line in [choice_fields.txt](../server/choice_fields.txt) is enough on the network side: tag, action, name in the game, then the fields. Beyond that you need a function in the DLL that checks and carries out the order, its tag in `applyFixed` in [MissionGate.cpp](../dll/MissionGate.cpp), and the place in Civ V's screens or source that sends it.

## Client and game

They use UDP on 127.0.0.1, with ports that the client chooses. Nothing from outside the PC is read.

An order packet is nine 32-bit numbers: `sequence, turn, owner, unit, mission, x, y, flags, shift`. A `unit` below zero is a tag for something other than a mission, for example -4 for research, -18 for war or -25 for chat. A click has 12 more bytes with its time and its place in the sequence. Trades carry their list of terms, and names and chat their text.

The client asks for the game's state with tag -6. The answer is JSON. If it is longer than 1 KB, it comes in parts with tag -130. Corrections use the same request with a tag of their own, and are followed by the new state.

End Turn has a second socket, so a held order never delays it.

## Server and game core

[core.py](../server/core.py) writes one request in a line to the game core's standard input. The answer is a line `REPLY` with JSON, or `ERROR`. `false` means that the rules don't allow the order. `match view …` reads something and changes nothing.
