#!/usr/bin/env python3
"""One-step installer for Houdini Copilot.

Standard library only; runs on Python 3.9+ (also Houdini's own Python).

What it does:
  1. finds this repo (the folder of this script)
  2. creates .venv and installs the MCP server's dependencies into it
     (mcp, httpx, pydantic)
  3. verifies the venv can import them
  4. writes the Houdini package file into every Houdini preferences folder
     (and retires the fxhoudinimcp.json an earlier version of this
     installer wrote, if it is still there)
  5. copies the AI_Workspace desktop file
  6. checks that the Claude Code CLI is on PATH
  7. prints what to do next

Run `python install.py --help` for the flags.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Exact versions with the SHA-256 of every file, made from requirements.in:
# a package changed on PyPI later is refused.
LOCK = "tools/requirements.txt"
MIN_HOUDINI = (20, 5)
COPILOT_PKG = "houdini_copilot.json"
OLD_PKG = "fxhoudinimcp.json"  # written by earlier versions of this installer
DESK_NAME = "AI_Workspace.desk"

_VERSION_RE = re.compile(r"^houdini(\d+)\.(\d+)$")
_BARE_VERSION_RE = re.compile(r"^(\d+)\.(\d+)$")


class InstallError(Exception):
    """An expected problem; main() prints the message without a traceback."""


class Report:
    """Collects one-line step results and what the user still has to do."""

    def __init__(self, out=None):
        self.done = []
        self.todo = []
        self.out = out if out is not None else print

    def step(self, label, text):
        self.out("[%s] %s" % (label, text))

    def did(self, text):
        self.done.append(text)

    def need(self, text):
        self.todo.append(text)


# ---------------------------------------------------------------- paths

def posix(path):
    """Forward-slash form of a path, as Houdini package files want."""
    return str(path).replace("\\", "/")


def venv_python(repo):
    repo = Path(repo)
    win = repo / ".venv" / "Scripts" / "python.exe"
    if win.exists() or os.name == "nt":
        return win
    return repo / ".venv" / "bin" / "python"


def _version_dirs(base, pattern):
    found = []
    try:
        entries = list(Path(base).iterdir())
    except OSError:
        return found
    for entry in entries:
        m = pattern.match(entry.name)
        if m and entry.is_dir():
            ver = (int(m.group(1)), int(m.group(2)))
            if ver >= MIN_HOUDINI:
                found.append((ver, entry))
    return found


def known_documents_folder():
    """The real Documents folder of this Windows user (it may have been moved
    to another drive or into OneDrive), or None when the OS cannot say."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort),
                        ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte * 8)]

        # FOLDERID_Documents {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
        guid = GUID(0xFDD39AD0, 0x238F, 0x46AF,
                    (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
        out = ctypes.c_wchar_p()
        shell = ctypes.windll.shell32
        shell.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p)]
        if shell.SHGetKnownFolderPath(ctypes.byref(guid), 0, None,
                                      ctypes.byref(out)) != 0:
            return None
        try:
            return Path(out.value) if out.value else None
        finally:
            ctypes.windll.ole32.CoTaskMemFree(out)
    except Exception:
        return None


def discover_prefs(home, platform=None, environ=None, documents=None):
    """Houdini preference folders (20.5+), newest last, for one platform.

    win32:  <Documents>\\houdiniX.Y (`documents` is the OS's Documents folder
            when known; ~/Documents and ~/OneDrive/Documents are fallbacks)
    darwin: ~/Library/Preferences/houdini/X.Y
    other:  ~/houdiniX.Y
    A HOUDINI_USER_PREF_DIR that points at an existing folder is added too.
    """
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    home = Path(home)
    found = []
    if platform == "win32":
        folders = ([Path(documents)] if documents else []) + [
            home / "Documents", home / "OneDrive" / "Documents"]
        for d in folders:
            found += _version_dirs(d, _VERSION_RE)
    elif platform == "darwin":
        found += _version_dirs(home / "Library" / "Preferences" / "houdini",
                               _BARE_VERSION_RE)
    else:
        found += _version_dirs(home, _VERSION_RE)
    paths = [path for _ver, path in sorted(found, key=lambda t: t[0])]
    custom = (environ.get("HOUDINI_USER_PREF_DIR") or "").strip()
    if custom and Path(custom).expanduser().is_dir():
        paths.append(Path(custom).expanduser())
    seen = set()
    result = []
    for path in paths:
        key = os.path.normcase(os.path.abspath(str(path)))
        if key not in seen:
            seen.add(key)
            result.append(path)
    return result


# ---------------------------------------------------------------- helpers

def _tail(text, n=3):
    lines = [l for l in (text or "").strip().splitlines() if l.strip()]
    return " / ".join(lines[-n:]) or "no output"


# ---------------------------------------------------------------- venv

def venv_is_ready(repo, runner=None):
    """True when the repo's venv imports mcp, httpx and pydantic and mcp is below 2."""
    runner = runner or subprocess.run
    py = venv_python(repo)
    if not py.exists():
        return False
    code = ("import mcp, httpx, pydantic, sys\n"
            "from importlib.metadata import version\n"
            "sys.exit(0 if int(version('mcp').split('.')[0]) < 2 else 1)\n")
    try:
        res = runner([str(py), "-c", code], capture_output=True, text=True)
    except OSError:
        return False
    return res.returncode == 0


def _run_checked(cmd, what, cwd=None, runner=None):
    runner = runner or subprocess.run
    try:
        res = runner(cmd, capture_output=True, text=True, cwd=cwd)
    except OSError as exc:
        raise InstallError("%s failed to start: %s" % (what, exc))
    if res.returncode != 0:
        raise InstallError("%s failed: %s" % (what, _tail(res.stderr or res.stdout)))


def plan_venv_commands(repo, uv=None, py_version=None, interpreter=None,
                       have_venv=False, force=False):
    """List of (description, argv) needed to build the venv. Pure function."""
    repo = Path(repo)
    py_version = py_version or sys.version_info[:2]
    interpreter = interpreter or sys.executable
    vpy = str(venv_python(repo))
    locked = ["--require-hashes", "-r", str(repo / LOCK)]
    cmds = []
    if uv:
        if not have_venv:
            cmds.append(("create .venv with uv",
                         [uv, "venv", str(repo / ".venv"), "--python", "3.12"]))
        cmds.append(("install mcp, httpx and pydantic with uv",
                     [uv, "pip", "install", "--python", vpy] + locked))
        return cmds
    if tuple(py_version) < (3, 10):
        raise InstallError(
            "Cannot create the virtual environment: uv is not installed and this "
            "Python is %d.%d (need 3.10+). Install uv (https://docs.astral.sh/uv/) "
            "or Python 3.12 (https://www.python.org/downloads/) and run the "
            "installer again." % tuple(py_version[:2]))
    if not have_venv:
        cmds.append(("create .venv with venv",
                     [interpreter, "-m", "venv", str(repo / ".venv")]))
    cmds.append(("install mcp, httpx and pydantic with pip",
                 [vpy, "-m", "pip", "install"] + locked))
    return cmds


def _run_planned(cmds, repo, report, runner):
    for desc, argv in cmds:
        report.step("venv", desc + " ...")
        _run_checked(argv, desc, cwd=str(repo), runner=runner)


def ensure_venv(repo, report, force=False, dry_run=False, skip=False,
                runner=None, which=None):
    repo = Path(repo)
    which = which or shutil.which
    if skip:
        report.step("venv", "skipped (--skip-venv)")
        return
    have_venv = venv_python(repo).exists()
    if have_venv and not force and venv_is_ready(repo, runner):
        report.step("venv", ".venv already has mcp (< 2), httpx and pydantic, nothing to do")
        return
    uv = which("uv")
    cmds = plan_venv_commands(repo, uv=uv, have_venv=have_venv, force=force)
    if dry_run:
        for desc, argv in cmds:
            report.step("venv", "would %s: %s" % (desc, " ".join(argv)))
        return
    try:
        _run_planned(cmds, repo, report, runner)
    except InstallError as exc:
        if not uv:
            raise
        # uv can be present but broken (blocked download, odd Python store).
        # Start over with this Python's own venv and pip.
        report.step("venv", "uv failed (%s); retrying with venv and pip" % exc)
        shutil.rmtree(repo / ".venv", ignore_errors=True)
        cmds = plan_venv_commands(repo, uv=None, have_venv=False, force=force)
        _run_planned(cmds, repo, report, runner)
    report.did("Prepared %s" % (repo / ".venv"))


def verify_venv(repo, report, dry_run=False, skip=False, runner=None):
    runner = runner or subprocess.run
    if dry_run or skip:
        report.step("verify", "skipped (%s)" % ("dry run" if dry_run else "--skip-venv"))
        return
    py = venv_python(repo)
    if not py.exists():
        raise InstallError("The virtual environment %s is missing. Run the "
                           "installer again without --skip-venv." % py)
    res = runner([str(py), "-c", "import mcp, httpx, pydantic"],
                 capture_output=True, text=True)
    if res.returncode != 0:
        raise InstallError(
            "The venv cannot import mcp, httpx and pydantic (%s). Run the installer "
            "again with --force." % _tail(res.stderr))
    report.step("verify", "venv imports mcp, httpx and pydantic")


# ---------------------------------------------------------------- package files

def copilot_package(repo):
    return {"env": [{"HOUDINI_COPILOT": {"value": posix(Path(repo) / "houdini"),
                                         "method": "default"}}],
            "path": "$HOUDINI_COPILOT"}


def _dump(data):
    return json.dumps(data, indent=4) + "\n"


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _fx_target(data):
    """Folder an fxhoudinimcp.json points at, or None."""
    try:
        for item in data.get("env", []):
            if "FXHOUDINIMCP" in item:
                v = item["FXHOUDINIMCP"]
                return v["value"] if isinstance(v, dict) else v
    except (AttributeError, TypeError, KeyError):
        pass
    return None


def write_copilot_package(prefs, repo, dry_run=False):
    """Returns 'created', 'unchanged' or 'replaced' (old file saved as .bak)."""
    pkg = Path(prefs) / "packages" / COPILOT_PKG
    want = copilot_package(repo)
    if pkg.exists():
        if _load(pkg) == want:
            return "unchanged"
        status = "replaced"
    else:
        status = "created"
    if not dry_run:
        pkg.parent.mkdir(parents=True, exist_ok=True)
        if status == "replaced":
            shutil.copy2(pkg, pkg.with_name(COPILOT_PKG + ".bak"))
        pkg.write_text(_dump(want), encoding="utf-8")
    return status


def _norm(path):
    return os.path.normcase(posix(path)).rstrip("/")


def retire_old_fx_package(prefs, repo, dry_run=False):
    """Handle the fxhoudinimcp.json an earlier installer wrote.

    Returns (status, target): 'none' (no such file), 'retired' (it pointed at
    <repo>/../fxhoudinimcp/houdini or <repo>/vendor/fxhoudinimcp/houdini and was
    renamed to fxhoudinimcp.json.bak) or 'foreign' (it points elsewhere, left
    alone). Nothing is changed in a dry run.
    """
    pkg = Path(prefs) / "packages" / OLD_PKG
    if not pkg.exists():
        return "none", None
    target = _fx_target(_load(pkg))
    ours = {_norm(Path(repo).parent / "fxhoudinimcp" / "houdini"),
            _norm(Path(repo).resolve().parent / "fxhoudinimcp" / "houdini"),
            _norm(Path(repo) / "vendor" / "fxhoudinimcp" / "houdini"),
            _norm(Path(repo).resolve() / "vendor" / "fxhoudinimcp" / "houdini")}
    if not isinstance(target, str) or _norm(target) not in ours:
        return "foreign", target
    if not dry_run:
        bak = pkg.with_name(OLD_PKG + ".bak")
        if bak.exists():
            bak.unlink()
        pkg.rename(bak)
    return "retired", target


# ---------------------------------------------------------------- desktop file

def copy_desktop(prefs, repo, dry_run=False):
    """Returns 'copied', 'unchanged', 'kept-newer' or 'missing-source'."""
    src = Path(repo) / "extras" / DESK_NAME
    if not src.is_file():
        return "missing-source"
    dst = Path(prefs) / "desktop" / DESK_NAME
    if dst.exists():
        if dst.read_bytes() == src.read_bytes():
            return "unchanged"
        if dst.stat().st_mtime > src.stat().st_mtime:
            return "kept-newer"
    if not dry_run:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    return "copied"


# ---------------------------------------------------------------- uninstall

def uninstall_prefs(prefs, repo, dry_run=False):
    """Remove only what this installer wrote. Returns list of removed paths."""
    removed = []
    pkg = Path(prefs) / "packages" / COPILOT_PKG
    data = _load(pkg) if pkg.exists() else None
    if data is not None and data == copilot_package(repo):
        removed.append(pkg)
    desk = Path(prefs) / "desktop" / DESK_NAME
    src = Path(repo) / "extras" / DESK_NAME
    if desk.exists() and src.is_file() and desk.read_bytes() == src.read_bytes():
        removed.append(desk)
    if not dry_run:
        for p in removed:
            p.unlink()
    return removed


# ---------------------------------------------------------------- claude CLI

def check_claude(which=None):
    which = which or shutil.which
    exe = which("claude")
    if exe:
        return True, "Claude Code CLI found: %s" % exe
    return False, "Claude Code CLI ('claude') not found on PATH"


# ---------------------------------------------------------------- driver

def build_parser():
    p = argparse.ArgumentParser(
        prog="install.py", description="Install Houdini Copilot into Houdini.")
    p.add_argument("--prefs", action="append", default=[], metavar="DIR",
                   help="Houdini preferences folder (repeatable); default: find all 20.5+")
    p.add_argument("--dry-run", action="store_true",
                   help="print what would happen, change nothing")
    p.add_argument("--skip-venv", action="store_true",
                   help="do not create or check the .venv")
    p.add_argument("--force", action="store_true",
                   help="reinstall the venv packages even if they look fine")
    p.add_argument("--no-desktop", action="store_true",
                   help="do not copy the AI_Workspace desktop")
    p.add_argument("--uninstall", action="store_true",
                   help="remove the Houdini package file and desktop file it wrote")
    return p


def resolve_prefs(given, home, real_home=False):
    if given:
        return [Path(p).expanduser() for p in given]
    # The OS's Documents folder only makes sense for the real home directory.
    return discover_prefs(home, documents=known_documents_folder() if real_home else None)


def run_uninstall(repo, prefs_list, dry_run, report):
    if not prefs_list:
        report.step("prefs", "no Houdini preferences folders found, nothing to remove")
    total = 0
    for prefs in prefs_list:
        removed = uninstall_prefs(prefs, repo, dry_run=dry_run)
        for p in removed:
            total += 1
            report.step("remove", "%s%s" % ("would remove " if dry_run else "removed ", p))
            if not dry_run:
                report.did("Removed %s" % p)
        if not removed:
            report.step("remove", "%s: nothing of ours to remove" % prefs)
    report.step("kept", "left alone: .venv and ~/.houdini_copilot "
                        "(your chats, notes and settings)")
    report.need("Restart Houdini so the panel disappears.")
    return 0


def run_install(args, repo, prefs_list, report):
    dry = args.dry_run
    ensure_venv(repo, report, force=args.force, dry_run=dry, skip=args.skip_venv)
    verify_venv(repo, report, dry_run=dry, skip=args.skip_venv)

    if not prefs_list:
        raise InstallError(
            "No Houdini 20.5+ preferences folder found. Start Houdini once so it "
            "creates one, or pass the folder with --prefs DIR "
            "(for example Documents\\houdini22.0).")
    for prefs in prefs_list:
        c = write_copilot_package(prefs, repo, dry_run=dry)
        verb = "would be " if dry else ""
        report.step("package", "%s: %s %s" % (
            prefs, COPILOT_PKG,
            "would be " + c if dry and c != "unchanged" else c))
        if not dry:
            if c != "unchanged":
                report.did("%s %s in %s" % (COPILOT_PKG, c, prefs))
            if c == "replaced":
                report.did("Old %s saved as %s.bak" % (COPILOT_PKG, COPILOT_PKG))
        status, target = retire_old_fx_package(prefs, repo, dry_run=dry)
        if status == "retired":
            report.step("package", "%s: %s the old %s (it pointed at %s)" % (
                prefs, "would retire" if dry else "retired", OLD_PKG, target))
            if not dry:
                report.did("Retired the old %s package file in %s (saved as %s.bak); "
                           "the bridge is now part of Houdini Copilot"
                           % (OLD_PKG[:-5], prefs, OLD_PKG))
        elif status == "foreign":
            report.step("package", "%s: %s points at %s, a separate install; "
                                   "left untouched" % (prefs, OLD_PKG, target))
        if not args.no_desktop:
            d = copy_desktop(prefs, repo, dry_run=dry)
            report.step("desktop", "%s: %s%s" % (prefs, verb if d == "copied" else "", d))
            if d == "copied" and not dry:
                report.did("Copied %s to %s" % (DESK_NAME, Path(prefs) / "desktop"))

    ok, msg = check_claude()
    report.step("claude", msg)
    if not ok:
        report.need("For Claude: install the Claude Code CLI "
                    "(https://claude.com/claude-code) and run 'claude auth login'. "
                    "Or pick another AI in the panel's Settings.")
    else:
        report.need("If Claude asks you to sign in, run 'claude auth login' once.")
    report.need("Restart Houdini.")
    report.need("Open the panel: any pane's tab menu > Copilot, or the Copilot shelf.")
    report.need("Pick your AI and model: Settings (the gear, top right of the panel).")
    return 0


def print_summary(report, dry_run):
    out = report.out
    out("")
    out("Summary%s" % (" (dry run, nothing was changed)" if dry_run else ""))
    if report.done:
        out("Done:")
        for item in report.done:
            out("  - " + item)
    elif not dry_run:
        out("Done: nothing needed changing.")
    if report.todo:
        out("Still to do:")
        for item in report.todo:
            out("  - " + item)


def main(argv=None, home=None):
    args = build_parser().parse_args(argv)
    report = Report()
    repo = Path(__file__).resolve().parent
    try:
        report.step("repo", str(repo))
        if not (repo / "houdini").is_dir():
            raise InstallError("%s has no 'houdini' folder; run install.py from the "
                               "Houdini Copilot download." % repo)
        prefs_list = resolve_prefs(args.prefs, Path(home) if home else Path.home(),
                                   real_home=home is None)
        if args.uninstall:
            code = run_uninstall(repo, prefs_list, args.dry_run, report)
        else:
            code = run_install(args, repo, prefs_list, report)
    except InstallError as exc:
        print("ERROR: %s" % exc)
        return 1
    except KeyboardInterrupt:
        print("Cancelled.")
        return 130
    except OSError as exc:
        print("ERROR: %s" % exc)
        return 1
    print_summary(report, args.dry_run)
    return code


if __name__ == "__main__":
    sys.exit(main())
