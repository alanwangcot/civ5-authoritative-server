# Civ V authoritative server

[中文说明](README.zh.md)

Multiplayer for Sid Meier's Civilization V: Brave New World in which a dedicated server, and not one of the players, decides what happens. The server runs the game's own rules without graphics. Every player's order goes to it, and every player's game repeats what it confirms.

- **No host.** Any player can leave, crash or restart. The match goes on, and they come back to it.
- **No resync screens.** Each game is compared with the server's after every order. A small difference is corrected in place. After a larger one, only that player's game loads the match again.
- **Fair clicks.** Orders made within the same 20 ms count as simultaneous, and lots decide who goes first. Everyone sees a result 200 ms after the click, so a nearby player has no advantage.
- **No lost matches.** The server writes every order down before anyone sees it. It can be killed at any moment and goes on from there.
- **Pauses and absent players.** The match waits two minutes for someone who drops out. Then Civ V's Deity AI plays for them until they return.
- **Chat commands.** `/pause`, `/who`, a vote with `/remake` for a new map in the running game, and [a place for your own](docs/commands.md).

It works with Civ V's own screens and with Enhanced User Interface (EUI). The rules are those of Brave New World, without any balance changes.

> **This is experimental.** It comes from the server of a larger mod, where people play whole matches on it. This plain version has been tested with complete matches between games without graphics. It has not yet been tried in Civ V itself on two real PCs. Read the [known limits](docs/limits.md) first: at most 8 people, no computer opponents besides city-states, no mods.

## How to start

You build it yourself, because the result contains files from your copy of the game that nobody may pass on.

1. [Build](docs/building.md) the game DLL, the server's game host and the client on a Windows PC.
2. [Host](docs/hosting.md) a match on Linux or Windows.
3. [Join](docs/playing.md) with Civ V on Windows.

```sh
python3 server/match.py create matches/first --address play.example.org --player Ann=egypt --player Bob
python3 server/match.py run matches/first
```

The first command writes one invitation file for each player. A player opens theirs with `Civ5Match.exe`, and Civ V loads the match.

## How it works

| Folder | |
|---|---|
| `dll/` | Changes to Firaxis' published game source. In a match the DLL holds each click until the server has decided it. |
| `host/` | Changes to [civ5-headless](https://github.com/ruskyandrei/civ5-headless), which runs that DLL without graphics. |
| `server/` | The match server in Python: order of clicks, journal, comparison, rules, commands and invitations. |
| `client/` | `Civ5Match.exe`, which connects a player's running game to the server. |
| `ui/` | The match screen, the chat and the installer that adapts Civ V's own screens. |
| `tests/` | Tests with and without the game. |

Start with [how it works](docs/how-it-works.md). The [protocol](docs/protocol.md) has the messages.

## Tests

These need neither the game nor a build:

```sh
python3 tests/test_match.py
python3 tests/test_rules.py
python3 tests/test_seats.py
lua5.1 tests/test_screens.lua
```

`tests/live.py` plays real matches between two games without graphics. It needs a build:

```sh
python3 tests/live.py war --windows-python ~/python-win/python.exe
```

## Licence

Everything outside `host/` is under the [Hextech Mayhem Noncommercial + NO CLAUDE License 1.0](LICENSE). It is free for any noncommercial purpose. The files in `host/` change a GPL program and are under [GPL-3.0-only](LICENSES/GPL-3.0.txt). See [the notices](NOTICE.md) for third-party work.

This project is not affiliated with Firaxis Games, 2K or Take-Two.
