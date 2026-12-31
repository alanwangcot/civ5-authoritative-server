# Copyright (c) 2026 Alan Wang
# SPDX-License-Identifier: GPL-3.0-only
"""Build the game host: civ5-headless with the changes in this folder.

    python host/build_host.py --vc "C:/Program Files (x86)/Microsoft Visual Studio 9.0/VC" --windows-sdk "C:/Program Files/Microsoft SDKs/Windows/v6.1"

civ5-headless runs the Windows game core without graphics. The server runs one
under Wine, and the tests run one for each player. This script downloads the
version named below and puts the result into build/host. The host and the files
in this folder are GPL-3.0-only. See docs/building.md.
"""
import argparse
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.request import urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/host"
UPSTREAM = "https://github.com/ruskyandrei/civ5-headless"
PIN = "35f44e758de7609622d578d76e48e3e40db138ee"
DATABASES = ("Civ5DebugDatabase.db", "Localization-Merged.db")
DEFAULT_GAME = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / (
    "Steam/steamapps/common/Sid Meier's Civilization V")
DEFAULT_CACHE = Path.home() / "Documents/My Games/Sid Meier's Civilization 5/cache"


def replace(path, old, new):
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise ValueError(f"Expected {old[:60]} once in {path}. Use civ5-headless {PIN}.")
    path.write_text(text.replace(old, new), encoding="utf-8")


def more_humans(host):
    # The resolved spec already supports taken slots. Upstream configures
    # only the local player, leaving all further slots on AI difficulty.
    setup = host / "setup/HHNewGame.cpp"
    start = 'HH_STEP("setGameType(GAME_SINGLE_PLAYER, GAME_NEW)", pg->setGameType(GAME_SINGLE_PLAYER, GAME_NEW));'
    replace(setup, start, '''if (kSpec["slots"].At(1)["status"].AsString() == "taken")
        HH_STEP("setGameType(GAME_NETWORK_MULTIPLAYER, GAME_NEW)", pg->setGameType(GAME_NETWORK_MULTIPLAYER, GAME_NEW));
    else
        ''' + start)
    assigned = "HH_STEP(HHFormat(\"setSlotStatus(%d, %s)\", (int)p, szStatus), pg->setSlotStatus(p, eStatus));"
    replace(setup, assigned, assigned + '''
        if (p != (PlayerTypes)0 && eStatus == SS_TAKEN) {
            HandicapTypes level = (HandicapTypes)kSpec["difficulty"]["id"].AsInt();
            HH_STEP(HHFormat("setHandicap(%d, %d)", (int)p, (int)level), pg->setHandicap(p, level));
            if (kIf.pPreGame2) HH_STEP(HHFormat("VerifyHandicap(%d)", (int)p), kIf.pPreGame2->VerifyHandicap(p));
        }''')
    reset = r'HH_STEP("SetGameOption(\"GAMEOPTION_SIMULTANEOUS_TURNS\", 0)", pg->SetGameOption("GAMEOPTION_SIMULTANEOUS_TURNS", 0));'
    replace(setup, reset, 'if (bLoaded || pg->gameType() != GAME_NETWORK_MULTIPLAYER) ' + reset)


def patch(host):
    # The pinned host's SDK targets a 64-bit seed extension. The unmodified
    # BNW interface our DLL implements returns a 32-bit Windows unsigned long.
    replace(host.parent / "sdk/CvGameCoreDLLUtil/include/CvDllInterfaces.h",
            "unsigned long long DLLCALL GetSeed() const", "unsigned long DLLCALL GetSeed() const")
    services = host / "engine/HHEngineServices.h"
    declaration = "bool HasReceivedTurnComplete(PlayerTypes ePlayer);"
    source = services.with_suffix(".cpp")
    # Make the SDK's real selection path observable. The stock host drops
    # sendPushMission in a stub even when the selected unit is valid.
    mission = "sendPushMission(int unit, MissionTypes mission, int x, int y, int flags, bool shift)"
    replace(services, "CITY_DO_TASK, MOVE_GREAT_WORKS", "CITY_DO_TASK, MOVE_GREAT_WORKS, PUSH_MISSION")
    case = "case HHNetMessage::MOVE_GREAT_WORKS:"
    replace(source, case, "case HHNetMessage::PUSH_MISSION: pHandler->ResponsePushMission("
            "(PlayerTypes)a[0], a[1], (MissionTypes)a[2], a[3], a[4], a[5], a[6] != 0); break;\n\t\t" + case)
    replace(services, declaration, declaration + "\n\tvoid sendTurnComplete();\n\tbool sendTurnUnready();" +
            "\n\tvoid HostTurnComplete(PlayerTypes id);\n\tbool HostTurnReopen(PlayerTypes id);" +
            "\n\tbool HostTurnAllComplete(unsigned living);" +
            "\n\tbool HasReceivedTurnAllComplete(PlayerTypes id);" +
            "\n\tbool HasSentTurnComplete();\n\tbool HasReceivedTurnAllCompleteFromAllPlayers();" +
            "\n\tvoid " + mission + ";\n\tint HostNativeSends() const;")
    callback = """static int hostMissionCount = 0;
int HHEngineUtility::HostNativeSends() const { return hostMissionCount; }
void HHEngineUtility::""" + mission + """
{
    ++hostMissionCount;
    Queue(HHNetMessage::PUSH_MISSION, "PushMission", ActivePlayer(), unit, mission, x, y, flags, shift);
}
"""
    # Only the server owns AI sync messages in a match.
    is_host = 'HH_IMPL_CALL("ICvEngineUtility1::IsHost");'
    replace(source, is_host + '\n\treturn true;', is_host + '\n\tconst char* seat = getenv("MATCH_SEAT");'
            '\n\treturn !seat || !strcmp(seat, "server");')
    publish = "void HHEngineUtility::PublishNewGameTurn(int) {"
    replace(source, publish, callback +
            "static unsigned hostCompleted; // One bit per seat\nstatic bool hostAllComplete;\n" +
            publish + " hostCompleted = 0; hostAllComplete = false;")
    # HumanTurnFrame calls the DLL's UpdateTestEndTurn. Remember its actual
    # button state instead of the pinned host's always-false UI stub.
    replace(services, "bool isFocused();", """bool isFocused();
    bool canEndTurn() const { return m_bCanEndTurn; }
    void setCanEndTurn(bool value) { m_bCanEndTurn = value; }""")
    replace(services, "bool m_bActivePlayerTurnStart;", "bool m_bActivePlayerTurnStart, m_bCanEndTurn;")
    replace(source, "m_bActivePlayerTurnStart(false),", "m_bActivePlayerTurnStart(false), m_bCanEndTurn(false),")
    # Notification lookup IDs are local to each player. The SDK broadcasts
    # additions for the active seat, but dismissals for every human.
    replace(source, "void HHUserInterface::RemoveNotification(int iID, PlayerTypes)",
            "void HHUserInterface::RemoveNotification(int iID, PlayerTypes player)")
    replace(source, "m_shownNotifications.erase(iID);",
            "std::map<int, PlayerTypes>::iterator it = m_shownNotifications.find(iID);\n"
            "\tif (it != m_shownNotifications.end() && it->second == player) m_shownNotifications.erase(it);")
    # In simultaneous turns the AI deactivates one update before the next
    # human phase starts. The single-player host would skip that phase.
    replace(source, 'HH_IMPL_CALL("ICvEngineUtility1::CanAdvanceTurn"); return true;',
            'HH_IMPL_CALL("ICvEngineUtility1::CanAdvanceTurn"); '
            'return !getenv("MATCH_SEAT") || HasReceivedTurnAllCompleteFromAllPlayers();')
    # Upstream AI autoplay never ends a human turn. Return that message to the DLL.
    replace(source, 'bool HHEngineUtility::HasReceivedTurnComplete(PlayerTypes) { HH_IMPL_CALL("ICvEngineUtility1::HasReceivedTurnComplete"); return false; }',
            """bool HHEngineUtility::HasReceivedTurnComplete(PlayerTypes id)
{ return id >= 0 && id < 8 && (hostCompleted & (1u << id)) != 0; }
bool HHEngineUtility::HasSentTurnComplete() { return HasReceivedTurnComplete(ActivePlayer()); }
bool HHEngineUtility::HasReceivedTurnAllComplete(PlayerTypes id)
{ return hostAllComplete && HasReceivedTurnComplete(id); }
bool HHEngineUtility::HasReceivedTurnAllCompleteFromAllPlayers()
{ return hostAllComplete; }
void HHEngineUtility::HostTurnComplete(PlayerTypes id)
{ if (id >= 0 && id < 8) hostCompleted |= 1u << id; }
bool HHEngineUtility::HostTurnReopen(PlayerTypes id) {
    if (hostAllComplete || !HasReceivedTurnComplete(id)) return false;
    hostCompleted &= ~(1u << id);
    return true;
}
bool HHEngineUtility::HostTurnAllComplete(unsigned living) {
    if (!living || (hostCompleted & living) != living || hostAllComplete) return false;
    hostAllComplete = true;
    return true;
}
void HHEngineUtility::sendTurnComplete() { HostTurnComplete(ActivePlayer()); }
bool HHEngineUtility::sendTurnUnready() {
    PlayerTypes id = ActivePlayer();
    if (id >= 0 && id < 8) {
        hostCompleted &= ~(1u << id);
        hostAllComplete = false;
    }
    return true;
}""")
    shutil.copyfile(Path(__file__).with_name("Worker.inl"), host / "setup/Worker.inl")
    # A save of the server keeps its multiplayer game type.
    replace(host / "setup/HHSaveGame.cpp", "if(h.gameType != GAME_SINGLE_PLAYER)",
            'if(h.gameType != GAME_SINGLE_PLAYER && !(h.gameType == GAME_NETWORK_MULTIPLAYER && '
            'getenv("MATCH_CORE") && getenv("MATCH_NETWORK_GAME")))')
    more_humans(host)
    run = "bool HHRunAutoplay(HHNewGameInterfaces& kIf, HHNewGameResult& kResult, int nTurns, int nIdleUpdates)\n{"
    replace(host / "setup/HHNewGame.cpp", run, '#include "Worker.inl"\n\n' + run +
            '\n\tif (getenv("MATCH_CORE")) return HostRun(kIf, kResult);')

def fetch(dest, source=None):
    """Put civ5-headless into DEST, from a local copy or from GitHub."""
    if source:
        for folder in ("host", "tools", "profiles", "sdk"):
            shutil.copytree(source / folder, dest / folder)
        shutil.copyfile(source / "LICENSE", dest / "LICENSE")
        return
    print("Downloading civ5-headless", PIN, flush=True)
    with urlopen(f"{UPSTREAM}/archive/{PIN}.zip", timeout=60) as reply:
        archive = zipfile.ZipFile(io.BytesIO(reply.read()))
    for item in archive.infolist():
        name = Path(*Path(item.filename).parts[1:])
        if item.is_dir() or name.parts[0] not in ("host", "tools", "profiles", "sdk", "LICENSE"):
            continue
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(archive.read(item))


def stage(game, cache, output):
    """Copy what the host needs from the installed game: the stock scripts, a few libraries and two databases."""
    copy = output / "game"
    for directory, subdirs, files in os.walk(game / "Assets"):
        root = Path(directory)
        if root == game / "Assets/DLC":
            subdirs[:] = [d for d in subdirs if d.startswith("DLC_") or d in ("Shared", "Tablet", "Expansion", "Expansion2")]
        for name in files:
            if Path(name).suffix.lower() in (".lua", ".civ5pkg") or name == "CvGameCore_Expansion2.dll":
                target = copy / root.relative_to(game) / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(root / name, target)
    for name in ("CvGameDatabaseWin32Final Release.dll", "CvLocalizationWin32Final Release.dll",
                 "lua51_Win32.dll", "zlib1.dll", "Locale/icudt44l.dat"):
        (copy / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(game / name, copy / name)
    for name in DATABASES:
        shutil.copyfile(cache / name, output / name)


def compile_host(source, vc, windows_sdk):
    # Use exactly the compiler and SDK that built the game core.
    replace(source / "tools/toolchain.py", "sdks = list(_windows_sdk_dirs())", f"sdks = [Path({str(windows_sdk)!r})]")
    subprocess.run([sys.executable, "-B", source / "tools/build_host.py", "--toolchain", vc.parent],
                   cwd=source, check=True, env=dict(os.environ, TEMP=str(source), TMP=str(source)))


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--vc", type=Path, required=True, help="VC folder of Visual C++ 2008 SP1")
    p.add_argument("--windows-sdk", type=Path, required=True, help="Windows SDK with matching headers and libraries")
    p.add_argument("--game", type=Path, default=DEFAULT_GAME, help="The installed game. It is only read")
    p.add_argument("--cache", type=Path, default=DEFAULT_CACHE,
                   help="Civ V's cache folder with its databases, after a start without any mods")
    p.add_argument("--source", type=Path, help=f"A local copy of civ5-headless {PIN} instead of a download")
    args = p.parse_args()
    for name in DATABASES:
        if not (args.cache / name).is_file():
            p.error(f"No {name} in {args.cache}. See docs/building.md.")
    source = ROOT / "build/host-source"
    if source.exists():
        p.error(f"Delete {source} first")
    source.mkdir(parents=True)
    fetch(source, args.source)
    patch(source / "host")
    compile_host(source, args.vc.resolve(), args.windows_sdk.resolve())
    OUT.mkdir(parents=True, exist_ok=True)
    built = Path((source / "out/latest.txt").read_text(encoding="utf-8").strip())
    shutil.copyfile(built / "civ5headless.exe", OUT / "civ5headless.exe")
    shutil.copyfile(source / "LICENSE", OUT / "LICENSE")
    shutil.copytree(source / "profiles", OUT / "profiles", dirs_exist_ok=True)
    stage(args.game, args.cache, OUT)
    print("Built", OUT / "civ5headless.exe", flush=True)


if __name__ == "__main__":
    main()
