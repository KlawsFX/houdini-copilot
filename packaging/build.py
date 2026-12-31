#!/usr/bin/env python3
"""Build the Houdini Copilot Windows Setup .exe.

    python packaging/build.py               stage the files, then run Inno Setup
    python packaging/build.py --stage-only  only stage (out/release/stage)

The file list comes from `git ls-files`, so untracked junk never ships.
Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
ISS = PACKAGING / "setup.iss"
RELEASE = ROOT / "out" / "release"
STAGE = RELEASE / "stage"
VERSION_FILE = ROOT / "houdini" / "scripts" / "python" / "houdini_copilot" / "__init__.py"

# What a tester needs. A path ending in "/" is a folder, anything else a file.
INCLUDE = [
    "houdini/",
    "tools/",
    "install.py",
    "LICENSE",
    "LICENSES/",
    "docs/user-guide.md",
    "docs/install.md",
    "docs/animate.md",
    "docs/teach-mode.md",
    "extras/",
    "usd/",
]
# Skipped even when tracked (checked on the /-separated path, any level).
EXCLUDE_PREFIXES = ["tools/community/"]
EXCLUDE_PARTS = {"__pycache__"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo")


class BuildError(Exception):
    pass


def read_version(path=VERSION_FILE):
    text = Path(path).read_text(encoding="utf-8")
    m = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', text, re.M)
    if not m:
        raise BuildError("no __version__ found in %s" % path)
    return m.group(1)


def wanted(rel):
    """True when the /-separated repo path `rel` belongs in the release."""
    if any(rel.startswith(p) for p in EXCLUDE_PREFIXES):
        return False
    if EXCLUDE_PARTS & set(rel.split("/")) or rel.endswith(EXCLUDE_SUFFIXES):
        return False
    for inc in INCLUDE:
        if inc.endswith("/"):
            if rel.startswith(inc):
                return True
        elif rel == inc:
            return True
    return False


def git_lines(*args, root=ROOT):
    res = subprocess.run(["git", *args], cwd=str(root), capture_output=True,
                         text=True, encoding="utf-8")
    if res.returncode != 0:
        raise BuildError("git %s failed: %s" % (" ".join(args), res.stderr.strip()))
    return [l for l in res.stdout.splitlines() if l]


def list_files(root=ROOT):
    """Tracked files that belong in the release (existing on disk only)."""
    files = [rel for rel in git_lines("-c", "core.quotepath=off", "ls-files",
                                      root=root)
             if wanted(rel) and (Path(root) / rel).is_file()]
    return sorted(files)


def untracked_that_would_ship(root=ROOT):
    """Untracked, not-ignored files inside the included folders (a warning aid)."""
    out = git_lines("-c", "core.quotepath=off", "ls-files", "--others",
                    "--exclude-standard", root=root)
    return sorted(rel for rel in out if wanted(rel))


def stage(root=ROOT, stage_dir=STAGE, with_untracked=False):
    root, stage_dir = Path(root), Path(stage_dir)
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True)
    files = list_files(root)
    if with_untracked:
        files = sorted(set(files) | {rel for rel in untracked_that_would_ship(root)
                                     if (root / rel).is_file()})
    for rel in files:
        dst = stage_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, dst)
    return files


def find_iscc():
    env = os.environ.get("ISCC")
    cands = [env] if env else []
    found = shutil.which("ISCC")
    if found:
        cands.append(found)
    for var, sub in (("ProgramFiles(x86)", "Inno Setup 6"),
                     ("ProgramFiles", "Inno Setup 6"),
                     ("LOCALAPPDATA", "Programs/Inno Setup 6")):
        base = os.environ.get(var)
        if base:
            cands.append(str(Path(base) / sub / "ISCC.exe"))
    for c in cands:
        if c and Path(c).is_file():
            return c
    raise BuildError("ISCC.exe (Inno Setup 6) not found. Install Inno Setup 6 "
                     "or set the ISCC environment variable to its path.")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def run_iscc(version, stage_dir=STAGE, out_dir=RELEASE):
    iscc = find_iscc()
    base = "HoudiniCopilot-Setup-%s" % version
    cmd = [iscc, "/Q", "/DAppVersion=%s" % version,
           "/DStageDir=%s" % stage_dir, "/O%s" % out_dir, "/F%s" % base, str(ISS)]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    res = subprocess.run(cmd, capture_output=True, text=True, creationflags=flags)
    if res.stdout.strip():
        print(res.stdout.strip())
    if res.returncode != 0:
        raise BuildError("ISCC failed (%d): %s" % (res.returncode, res.stderr.strip()))
    exe = Path(out_dir) / (base + ".exe")
    if not exe.is_file():
        raise BuildError("ISCC finished but %s was not created" % exe)
    return exe


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the Houdini Copilot Setup .exe")
    ap.add_argument("--stage-only", action="store_true",
                    help="stage the files, skip Inno Setup")
    ap.add_argument("--with-untracked", action="store_true",
                    help="also ship new files git does not track yet")
    args = ap.parse_args(argv)
    try:
        version = read_version()
        print("version %s" % version)
        new = untracked_that_would_ship()
        if new and not args.with_untracked:
            # Tracked code may import them: a Setup without them is broken.
            raise BuildError(
                "%d new files are not tracked by git and would be left out:\n  %s\n"
                "git add them, or pass --with-untracked to ship them as they are."
                % (len(new), "\n  ".join(new[:12] + (["..."] if len(new) > 12 else []))))
        for rel in new:
            print("shipping untracked: %s" % rel)
        files = stage(with_untracked=args.with_untracked)
        print("staged %d files in %s" % (len(files), STAGE))
        if args.stage_only:
            return 0
        exe = run_iscc(version)
    except BuildError as exc:
        print("ERROR: %s" % exc)
        return 1
    print("exe    %s" % exe)
    print("size   %d bytes (%.1f MB)" % (exe.stat().st_size, exe.stat().st_size / 1048576))
    print("sha256 %s" % sha256(exe))
    return 0


if __name__ == "__main__":
    sys.exit(main())
