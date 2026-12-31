# Copyright (c) 2026 Alan Wang
"""Compile the match client into build/client/Civ5Match.exe.

    py client/build.py

It needs only the C# compiler that is part of Windows. The program runs on
Windows 10 and later without any installation.
"""
import argparse
import os
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FRAMEWORK = Path(os.environ.get("WINDIR", "C:/Windows")) / "Microsoft.NET/Framework64/v4.0.30319"


def build(compiler, more=()):
    output = ROOT / "build/client"
    output.mkdir(parents=True, exist_ok=True)
    fields = ROOT / "server/choice_fields.txt"  # Shared with the server and the DLL
    subprocess.run([*compiler, "/nologo", "/target:exe", "/platform:anycpu", "/optimize+", "/warnaserror+", "/codepage:65001",
                    f"/out:{output / 'Civ5Match.exe'}", f"/resource:{fields},choice_fields.txt", *more,
                    *sorted(map(str, HERE.glob("*.cs")))], check=True)
    return output / "Civ5Match.exe"


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    print(build([FRAMEWORK / "csc.exe"], ["/reference:System.Web.Extensions.dll"]))
