# Playing

You need Windows, Civilization V with Brave New World on Steam, and from whoever hosts the match:

- your own invitation, a `.civ5join` file. Keep it to yourself, because whoever has it can take your seat.
- this repository with the same `build/dll` and `build/client` that the server uses. [Building](building.md) explains why there is no public download.

## Installing

Close Civ V, then run this in the repository's folder:

```bat
py ui/install.py
```

It needs [Python](https://www.python.org/downloads/). If Civ V is not in Steam's default folder, add `--game "D:\SteamLibrary\steamapps\common\Sid Meier's Civilization V"`.

The script adds one folder, `Assets\DLC\ServerMatch`. It has the match DLL and changed copies of Civ V's screens. If you use EUI, it changes copies of EUI's screens. Install or remove EUI first and run the script again after such a change.

**While the folder is there, every game of Civ V uses the match DLL.** Remove it before you play with other people in Civ V's own multiplayer:

```bat
py ui/install.py --remove
```

## Joining

Drag your invitation onto `build\client\Civ5Match.exe`, or type:

```bat
build\client\Civ5Match.exe 1-Ann.civ5join
```

Civ V starts, and the match loads from the main menu without a click. Leave the small window of `Civ5Match.exe` open while you play. It is your connection.

Play as usual. Orders take 0.2 seconds to show. Everyone plays at the same time, and you can take back End Turn as long as someone else is still busy.

- To leave, quit to the main menu or close the game. Open the invitation again to return, or press **Return to the match** in the menu.
- If your connection breaks, keep the game open. It comes back by itself.
- If your game no longer matches the server, it loads the match again by itself.
- The match cannot be saved. The server keeps it.

In the chat, `/help` lists the [commands](commands.md). The score list shows everyone's connection time.

## Problems

- **"This match needs the match files …"** Your files are from another build. Get the same ones as the server and run `ui/install.py` again.
- **"This seat is still connected."** Your last game has not let go of the seat. Close it, or wait up to three minutes.
- **Nothing happens in the menu.** Civ V's folder under My Games may not be in your Documents. Add `--profile` with that folder.
- **"This version of Civ V's screens is not supported."** Another mod or another EUI version changed a screen that the installer needs. EUI 1.29i works.
