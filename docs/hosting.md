# Hosting a match

## What the server needs

- Linux with [Wine](https://www.winehq.org/) that can run 32-bit programs, or Windows.
- Python 3.11 or newer, and `openssl`.
- This repository with `build/dll` and `build/host` from [the build](building.md). The server does not need the game itself, Steam or a screen.
- One TCP port that players can reach, 17300 by default. Open it in the firewall, and forward it if the server is behind a router.

A match uses about 200 MB of memory at the start, and more as the map fills. The game core uses one processor core while it plays the city-states' turn, and little at other times.

## Creating a match

```sh
python3 server/match.py create matches/first --address play.example.org \
    --player Ann=egypt --player Bob --player "Chen Wei=china" \
    --map Pangaea --speed quick --difficulty prince --rule no_barbarians
```

`--address` is the host name or IP address that the players connect to. Two to eight players can take part, and a player without a civilization gets a random one.

`python3 server/match.py names` lists all maps, civilizations and other names. `python3 server/match.py names Pangaea` lists the options of one map for `--map-option`. `python3 server/match.py create -h` explains every setting.

The folder now has:

| | |
|---|---|
| `invitations/1-Ann.civ5join` … | One for each player. **Send each to its player only.** Whoever has the file can take that seat. |
| `match.json` | The settings |
| `match.crt`, `match.key`, `tickets.json` | What the server recognizes the invitations by. Keep them private. |

An invitation is good for the whole match, also after a remake, and for no other. The certificate is valid for a year.

## Running it

```sh
python3 server/match.py run matches/first
```

The first start takes longer, because it makes the map and, on Linux, a folder for Wine. After that the server waits for the players and prints what happens. The first turn opens once everyone has joined.

Stop it with Ctrl+C and start it again with the same command at any time. The match goes on where it was. If something fails, it restarts by itself, up to three times within 15 minutes. When the match has a winner, the command says so and ends.

On Linux you can let systemd keep it running:

```ini
[Service]
User=civ5
WorkingDirectory=/opt/civ5-server
ExecStart=/usr/bin/python3 server/match.py run /var/lib/civ5/first
Restart=on-failure
```

Use an ordinary user without other rights. It must be able to write to `build/`, because the first start on Linux makes a Wine folder there, `build/wine`, of about 1.5 GB. To keep it elsewhere, set `WINEPREFIX`. Several matches can run at the same time on different ports.

## Updating

A match can only go on with the DLL build it was started with. Keep the old copy of this repository with its `build/` until the match is over.

## When something goes wrong

- **Player can't connect.** Check the port and the address in the invitation. A changed address needs a new match, because the certificate names it.
- **"Seat 1 differs on turn …"** A game was not equal to the server's. The message is harmless if nothing follows. Otherwise that player's game loads the match again.
- **"Seat 1's whole game differs from the server in: …"** A difference that the player can't see. Please report it with the lines before it.
- **"Undone on turn …"** The game core failed on an order. The match restarted without it.

The journal has the whole match. Copy the folder to keep a match for later. Remove `tickets.json`, `match.key` and `invitations/` before you give it to anyone.
