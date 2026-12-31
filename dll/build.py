# Copyright (c) 2026 Alan Wang
"""Build the match game core from Firaxis' SDK sources and the files in this folder.

    python dll/build.py --vc "C:/Program Files (x86)/Microsoft Visual Studio 9.0/VC" --windows-sdk "C:/Program Files/Microsoft SDKs/Windows/v6.1"

It needs the 32-bit Visual C++ 2008 compiler, as the game does. The result is
build/dll/CvGameCore_Expansion2.dll. See docs/building.md.
"""
import argparse
import filecmp
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from patch import PROJECT, PROJECT_FILE, patch

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/dll"
NS = {"m": "http://schemas.microsoft.com/developer/msbuild/2003"}
DEFAULT_SDK = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / (
    "Steam/steamapps/common/Sid Meier's Civilization V SDK/CvGameCoreSource")


def run_response(tool, args, path, env, cwd):
    path.write_text("\n".join(subprocess.list2cmdline([str(arg)]) for arg in args),
                    encoding="mbcs")
    subprocess.run([str(tool), "@" + str(path)], cwd=cwd, env=env, check=True)


def locate(base, files):
    for path in files:
        path = base / path
        if path.exists():
            return path
    raise SystemExit(f"Missing {files[0]} under {base}. See docs/building.md.")


def sdk_dirs(prop, source):
    return [str(source / item.replace("$(SolutionDir)", "").strip("\\/"))
            for item in prop.split(";") if "$(SolutionDir)" in item]


def stage_project(root, stage):
    excluded = shutil.ignore_patterns("BuildTemp", "BuildOutput", ".vs", "*.sdf", "*.suo")

    def changed_only(src, dst):
        dst = Path(dst)
        if not dst.exists() or not filecmp.cmp(src, dst, shallow=False):
            shutil.copyfile(src, dst)
        return str(dst)

    # The edits rely on exact original text. Patch a clean copy, then update
    # only the changed files in the compiler's own folder.
    with tempfile.TemporaryDirectory(dir=stage.parent) as temp:
        patched = Path(temp) / "sdk"
        shutil.copytree(root, patched, ignore=excluded)
        patch(patched / PROJECT)
        shutil.copytree(patched, stage, dirs_exist_ok=True, copy_function=changed_only)


def build(args):
    version = args.build_id
    if any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for ch in version):
        raise SystemExit("Build ID must use letters, digits, dot, hyphen or underscore")
    root = args.sdk.resolve()
    if not (root / PROJECT / PROJECT_FILE).is_file():
        raise SystemExit(f"Firaxis Expansion2 SDK not found in {root}")
    vc = args.vc.resolve()
    platform_sdk = args.windows_sdk.resolve()
    compiler = locate(vc, ["bin/cl.exe", "bin/x86/cl.exe"])
    linker = locate(vc, ["bin/link.exe", "bin/x86/link.exe"])
    windows_h = locate(platform_sdk, ["Include/Windows.h"])
    kernel_lib = locate(platform_sdk, ["Lib/kernel32.lib", "Lib/x86/kernel32.lib"])
    manifest_tool = locate(platform_sdk, ["Bin/mt.exe", "Bin/x86/mt.exe"])
    vc_lib = locate(vc, ["lib/msvcrt.lib", "lib/x86/msvcrt.lib"])
    bindir = compiler.parent
    env = os.environ.copy()
    env["PATH"] = os.pathsep.join([str(bindir), str(vc.parent / "Common7/IDE"),
                                   str(manifest_tool.parent), env["PATH"]])
    compiler_banner = subprocess.run([str(compiler)], env=env, capture_output=True).stderr
    if b"15.00." not in compiler_banner:
        raise SystemExit(f"Expected a Microsoft VC9 (15.00) x86 compiler at {compiler}")
    env["INCLUDE"] = os.pathsep.join([str(vc / "include"), str(windows_h.parent)])
    env["LIB"] = os.pathsep.join([str(vc_lib.parent), str(kernel_lib.parent)])

    stage, objects = OUT / "sdk", OUT / "obj"
    objects.mkdir(parents=True, exist_ok=True)
    stage_project(root, stage)
    project = stage / PROJECT

    config = ET.parse(project / PROJECT_FILE)
    compile_config = config.find(".//m:ItemDefinitionGroup/m:ClCompile", NS)
    link_config = config.find(".//m:ItemDefinitionGroup/m:Link", NS)
    include = objects / "MatchBuildId.h"
    defines = f'#define MATCH_BUILD_ID "{version}"\n'
    if not include.exists() or include.read_text() != defines:
        include.write_text(defines, encoding="ascii")

    cflags = ["/nologo", "/c", "/MD", "/EHsc", "/O2", "/Ob2", "/Oi", "/Oy",
              "/GS-", "/Gy", "/fp:strict", "/W3", "/Z7", "/Zm180", "/I" + str(project),
              "/FI" + str(include), "/Fo" + str(objects) + "\\"]
    cflags.extend("/I" + inc for inc in sdk_dirs(
        compile_config.findtext("m:AdditionalIncludeDirectories", namespaces=NS), stage))
    cflags.extend("/D" + flag for flag in compile_config.findtext(
        "m:PreprocessorDefinitions", namespaces=NS).split(";") if flag and "%" not in flag)

    sources = []
    pch = None
    plain = []
    for item in config.findall(".//m:ItemGroup/m:ClCompile", NS):
        path = project / item.attrib["Include"]
        if item.findtext("m:ExcludedFromBuild", namespaces=NS) == "true":
            continue
        policy = item.findtext("m:PrecompiledHeader", namespaces=NS)
        if policy == "Create":
            pch = path
        elif policy == "NotUsing":
            plain.append(path)
        else:
            sources.append(path)
    if pch is None:
        raise SystemExit("Missing precompiled header source")
    all_sources = [pch] + sources + plain
    obj_names = [p.stem.lower() for p in all_sources]
    if len(obj_names) != len(set(obj_names)):
        raise SystemExit("Project has colliding object filenames")
    pchfile = objects / "BNW.pch"
    pchflags = ["/Fp" + str(pchfile)]
    # A changed header rebuilds everything, a changed source file only itself.
    headers = [p for p in project.rglob("*") if p.suffix.lower() in (".h", ".hpp", ".inl")]
    newest_header = max(p.stat().st_mtime for p in headers + [include, Path(__file__)])

    def stale(path):
        obj = objects / (path.stem + ".obj")
        return not obj.exists() or obj.stat().st_mtime < max(newest_header, path.stat().st_mtime)

    if stale(pch) or not pchfile.exists():
        run_response(compiler, cflags + pchflags + ["/YcCvGameCoreDLLPCH.h", pch],
                     objects / "pch.rsp", env, project)
    for group, extra, prefix in [(sources, pchflags + ["/YuCvGameCoreDLLPCH.h"], "core"),
                                 (plain, [], "plain")]:
        changed = [p for p in group if stale(p)]
        if changed:
            run_response(compiler, cflags + extra + ["/MP" + str(args.jobs)] + changed,
                         objects / (prefix + ".rsp"), env, project)
    dll = OUT / "CvGameCore_Expansion2.dll"
    # Express does not ship the MFC resource header. This SDK resource only
    # needs the Win32 language and VERSIONINFO constants from WinResrc.h.
    rc_text = (project / "CvGameCoreDLL.rc").read_text(encoding="mbcs")
    rc = objects / "version.rc"
    rc.write_text(rc_text.replace('"afxres.h"', '"WinResrc.h"'), encoding="mbcs")
    res = objects / "version.res"
    subprocess.run([str(locate(platform_sdk, ["Bin/rc.exe", "Bin/x86/rc.exe"])),
                    "/i", str(project), "/fo", str(res), str(rc)], env=env, check=True)
    paths = sdk_dirs(link_config.findtext("m:AdditionalLibraryDirectories", namespaces=NS), stage)
    deps = [x for x in link_config.findtext("m:AdditionalDependencies", namespaces=NS).split(";")
            if x and "%" not in x]
    lflags = ["/nologo", "/DLL", "/MACHINE:X86", "/INCREMENTAL:NO", "/LARGEADDRESSAWARE",
              "/OPT:REF", "/OPT:ICF", "/DEF:" + str(project / "CvGameCoreDLL.def"),
              "/OUT:" + str(dll), "/MAP:" + str(OUT / "CvGameCore_Expansion2.map"),
              "/MANIFEST", "/MANIFESTFILE:" + str(objects / "dll.manifest")]
    run_response(linker, lflags + ["/LIBPATH:" + s for s in paths] + deps + [res]
                 + [objects / (p.stem + ".obj") for p in all_sources],
                 objects / "link.rsp", env, project)
    subprocess.run([str(manifest_tool), "-nologo", "-manifest", str(objects / "dll.manifest"),
                    "-outputresource:" + str(dll) + ";#2"], env=env, check=True)
    (OUT / "build-id.txt").write_text(version + "\n", encoding="ascii")
    print(f"Built {dll}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--sdk", type=Path, default=DEFAULT_SDK, help="CvGameCoreSource of the Civilization V SDK")
    parser.add_argument("--vc", type=Path, required=True, help="VC folder of Visual C++ 2008")
    parser.add_argument("--windows-sdk", type=Path, required=True, help="Windows SDK with matching headers and libraries")
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--build-id", default="local", help="Name of this build. The server and all players need the same one")
    build(parser.parse_args())
