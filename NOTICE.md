# Notices

Copyright (c) 2026 Alan Wang

| What | Licence |
|---|---|
| Everything in this repository outside `host/` | [Hextech Mayhem Noncommercial + NO CLAUDE License 1.0](LICENSE) |
| `host/` | [GPL-3.0-only](LICENSES/GPL-3.0.txt), like the program it changes |

Work by others that this project uses. None of it is in this repository:

- **[civ5-headless](https://github.com/ruskyandrei/civ5-headless)** by ruskyandrei, GPL-3.0. `host/build_host.py` downloads one fixed version and applies the changes in `host/`. The server and the tests run the result as a separate program and talk to it over its standard input and output.
- **The Civilization V SDK** by Firaxis Games. `dll/patch.py` changes your own copy of the game source while it builds the DLL. The SDK comes with the game on Steam under its own terms.
- **Civilization V's screens** by Firaxis Games and **[Enhanced User Interface](https://forums.civfanatics.com/resources/enhanced-user-interface.24303/)** by bc1. `ui/install.py` changes copies of the files in your own installation.

So the folders `build/` and `Assets/DLC/ServerMatch` contain other people's work. Do not publish them or pass them on.

Sid Meier's Civilization V is a trademark of Take-Two Interactive Software, Inc. This project is not affiliated with or endorsed by Firaxis Games, 2K or Take-Two.
