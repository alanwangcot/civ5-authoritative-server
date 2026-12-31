# Building

The build uses files from your own copy of the game, so there are no finished downloads. You build once on a Windows PC and copy the results to where they are needed.

| Result | From | Needed by |
|---|---|---|
| `build/dll/` | `dll/build.py` | the server and every player |
| `build/host/` | `host/build_host.py` | the server |
| `build/client/` | `client/build.py` | every player |

**Do not publish `build/`.** The DLL is Firaxis' code, and `build/host` has scripts, libraries and databases from the game. Everyone who plays needs their own copy of the game.

## What you need

- Windows 10 or 11, and [Python](https://www.python.org/downloads/) 3.11 or newer.
- Civilization V with Gods & Kings and Brave New World on Steam, in its last version 1.0.3.279.
- *Sid Meier's Civilization V SDK* from Steam (Library → Tools). It has the source of the game DLL.
- Visual C++ 2008 with Service Pack 1, 32-bit, and the Windows SDK v6.0A that comes with it. Civ V needs a DLL from exactly this compiler. The free [Visual C++ 2008 Express SP1](https://download.microsoft.com/download/e/8/e/e8eeb394-7f42-4963-a2d8-29559b738298/VS2008ExpressWithSP1ENUX1504728.iso) from Microsoft has both.
- The game's databases. Start Civ V once without any mods and open the main menu. They are then in `Documents\My Games\Sid Meier's Civilization 5\cache`.

## The game DLL

```bat
py dll/build.py --vc "C:\Program Files (x86)\Microsoft Visual Studio 9.0\VC" --windows-sdk "C:\Program Files\Microsoft SDKs\Windows\v6.0A"
```

If the SDK from Steam is not in the default place, add `--sdk` with its folder `CvGameCoreSource`.

The script copies the source, changes it as [patch.py](../dll/patch.py) says, and compiles it. Your SDK stays as it is. Every build has an ID, which you can choose with `--build-id`. The server, the invitations and all players must have the same one, so give everyone the same files and do not build separately.

## The server's game host

```bat
py host/build_host.py --vc "C:\Program Files (x86)\Microsoft Visual Studio 9.0\VC" --windows-sdk "C:\Program Files\Microsoft SDKs\Windows\v6.0A"
```

It downloads one fixed version of [civ5-headless](https://github.com/ruskyandrei/civ5-headless), applies the changes in `host/`, compiles it and copies what it needs from the game. Use `--game` and `--cache` if the game or its cache folder is somewhere else.

## The client

```bat
py client/build.py
```

It uses the C# compiler that is part of Windows.

## Checking the build

On Windows:

```bat
py tests/live.py talk
```

This plays a short real match on your PC, without a screen: a server and two players who chat, vote and get a new map. `war`, `away` and `long` cover fighting, lost connections, a killed server and forty ordinary turns. `client` joins, leaves and returns with the whole client program. Each takes one to two minutes.
