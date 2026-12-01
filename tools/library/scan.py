"""Scan a folder of Houdini course and project files into compact JSON dumps.

    python -I tools/library/scan.py "<library root>" [--only <subfolder>]

No model is involved. It finds scenes, HDAs, subtitles and VEX files (loose
and inside zips), stages the zip members, dedupes by content hash, then dumps
every scene and HDA through hython: one licence tier at a time (.hip, then
.hiplc, then .hipnc), in chunks, each chunk in a fresh process that is
restarted after a crash or a hang. Reruns skip what is already done.
"""

import argparse
import collections
import glob
import hashlib
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

SCENE = {".hip": 0, ".hiplc": 1, ".hipnc": 2}
HDA = {".hda": 0, ".otl": 0, ".hdalc": 1, ".otllc": 1, ".hdanc": 2, ".otlnc": 2}
TEXT = {".srt", ".vfl"}
SKIP_DIRS = {"backup", "__macosx", ".git"}
BAK = re.compile(r"_bak\d+\.", re.I)
MAX_MEMBER = 4 << 30
DUMP_VERSION = 3                 # keep equal to DUMP_VERSION in dump_scene.py
DUMP_V = re.compile(r'"v"\s*:\s*(\d+)')
HERE = Path(__file__).resolve().parent


def kind_of(ext):
    if ext in SCENE:
        return "scene", SCENE[ext]
    if ext in HDA:
        return "hda", HDA[ext]
    if ext in TEXT:
        return "text", 0
    return None, 0


def find_hython():
    hfs = os.environ.get("HFS")
    if hfs and Path(hfs, "bin", "hython.exe").exists():
        return str(Path(hfs, "bin", "hython.exe"))
    found = sorted(glob.glob(r"C:\Program Files\Side Effects Software\Houdini *\bin\hython.exe"))
    return found[-1] if found else None


def sha_file(path):
    digest = hashlib.sha1()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_member(name):
    parts = [p.replace(":", "_") for p in re.split(r"[\\/]+", name) if p not in ("", ".", "..")]
    return Path(*parts) if parts else None


def skipped(parts, name):
    return any(p.lower() in SKIP_DIRS for p in parts) or bool(BAK.search(name))


class Library:
    def __init__(self, root, out):
        self.root, self.out = Path(root), Path(out)
        self.stage, self.dumps = self.out / "stage", self.out / "dumps"
        self.stage.mkdir(parents=True, exist_ok=True)
        self.dumps.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.out / "manifest.json"
        self.files, self.seen = {}, {}
        if self.manifest_path.exists():
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            self.files, self.seen = data["files"], data["seen"]
        self.warnings = []

    def save(self):
        text = json.dumps({"files": self.files, "seen": self.seen}, ensure_ascii=False)
        self.manifest_path.write_text(text, encoding="utf-8")

    def labels(self, path):
        parts = Path(path).relative_to(self.root).parts
        return parts[0], (parts[1] if len(parts) > 2 else parts[0])

    def add(self, sha, ext, path, src, origin, size, hdas=(), archive=None):
        """`archive` is the absolute path of the zip a member came from."""
        kind, tier = kind_of(ext)
        if sha in self.files:
            old = self.files[sha]
            if archive and "zip" not in old and old.get("src") == src:
                old["zip"] = archive         # an older manifest learns its archive
            return
        topic, course = self.labels(origin)
        self.files[sha] = {"sha": sha, "kind": kind, "ext": ext, "tier": tier,
                           "path": str(path), "src": src, "topic": topic, "course": course,
                           "size": size, "hdas": list(hdas)[:30]}
        if archive:
            self.files[sha]["zip"] = archive

    def scan_zip(self, path, key):
        staged = self.stage / hashlib.sha1(str(path).encode("utf-8")).hexdigest()[:10]
        rel = str(path.relative_to(self.root))
        members = []
        try:
            with zipfile.ZipFile(path) as archive:
                for info in archive.infolist():
                    ext = Path(info.filename).suffix.lower()
                    member = safe_member(info.filename)
                    if (info.is_dir() or kind_of(ext)[0] is None or member is None
                            or info.file_size > MAX_MEMBER
                            or skipped(member.parts[:-1], member.name)):
                        continue
                    try:
                        blob = archive.read(info)
                    except Exception as exc:
                        self.warnings.append(f"{rel}!{info.filename}: {exc}")
                        continue
                    target = staged / member
                    if not target.exists():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(blob)
                    members.append([hashlib.sha1(blob).hexdigest(), ext, str(target),
                                    f"{rel}!{info.filename}", len(blob)])
        except Exception as exc:
            self.warnings.append(f"{rel}: {exc}")
        self.seen[key] = members
        return members

    def discover(self, base):
        loose_hdas = collections.defaultdict(list)
        scenes = []
        for folder, dirs, names in os.walk(base):
            dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS]
            for name in names:
                path = Path(folder, name)
                ext = path.suffix.lower()
                if ext != ".zip" and kind_of(ext)[0] is None or BAK.search(name):
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                key = f"{path}|{stat.st_size}|{stat.st_mtime_ns}"
                if ext == ".zip":
                    members = self.seen.get(key)
                    if members is None:
                        members = self.scan_zip(path, key)
                    hdas = [m[2] for m in members if m[1] in HDA]
                    for sha, mext, staged, src, size in members:
                        self.add(sha, mext, staged, src, path, size,
                                 hdas if mext in SCENE else (),
                                 archive=os.path.abspath(path))
                    continue
                sha = self.seen.get(key)
                if sha is None:
                    sha = self.seen[key] = sha_file(path)
                if ext in HDA:
                    loose_hdas[str(path.parent).lower()].append(str(path))
                if ext in SCENE:
                    scenes.append((sha, path))
                self.add(sha, ext, path, str(path.relative_to(self.root)), path, stat.st_size)
        for sha, path in scenes:
            near = [path.parent, path.parent / "otls", path.parent / "hda",
                    path.parent.parent / "otls", path.parent.parent / "hda"]
            hdas = [h for d in near for h in loose_hdas.get(str(d).lower(), ())]
            if hdas and self.files[sha]["path"] == str(path):
                self.files[sha]["hdas"] = hdas[:30]
        self.save()


def pump(stream, lines):
    for line in stream:
        lines.put(line.rstrip("\n"))
    lines.put(None)


def run_chunk(hython, entries, dumps, log):
    """One hython process over these entries. Returns (files started, output tail)."""
    chunk_file = dumps / "_chunk.json"
    chunk_file.write_text(json.dumps(entries), encoding="utf-8")
    # A HOME variable (Git Bash sets one) moves Houdini's preference folder.
    env = {k: v for k, v in os.environ.items() if k.upper() != "HOME"}
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen([hython, str(HERE / "dump_scene.py"), str(chunk_file)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", env=env,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    lines = queue.Queue()
    threading.Thread(target=pump, args=(proc.stdout, lines), daemon=True).start()
    by_sha = {e["sha"]: e for e in entries}
    current, started, reason = None, 0, None
    deadline = time.time() + 300
    tail = collections.deque(maxlen=25)
    while True:
        try:
            line = lines.get(timeout=1)
        except queue.Empty:
            if time.time() > deadline:
                reason = "timeout"
                proc.kill()
                break
            continue
        if line is None:
            break
        if line.startswith("@@START "):
            current = line.split()[1]
            started += 1
            deadline = time.time() + 180 + by_sha[current]["size"] / (1 << 20) * 2
        elif line.startswith(("@@DONE ", "@@FAIL ")):
            current = None
            deadline = time.time() + 180
        else:
            tail.append(line)
            log.write(line + "\n")
    proc.wait()
    if current is not None:
        message = reason or f"hython exited with code {proc.returncode}"
        (dumps / f"{current}.err").write_text(message, encoding="utf-8")
    return started, list(tail)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("root", help="library root, for example the Houdini tutorials folder")
    parser.add_argument("--only", help="scan just this subfolder of the root")
    parser.add_argument("--out", default=str(Path.home() / ".houdini_copilot" / "library"))
    parser.add_argument("--hython", default=find_hython())
    parser.add_argument("--chunk", type=int, default=40)
    parser.add_argument("--limit", type=int, help="dump at most this many files")
    parser.add_argument("--retry-failed", action="store_true")
    parser.add_argument("--redump-old", action="store_true",
                        help="dump again the files whose dump predates sharing "
                             "(needed before an older library can be shared)")
    args = parser.parse_args()

    library = Library(args.root, args.out)
    base = library.root / args.only if args.only else library.root
    if not base.is_dir():
        sys.exit(f"not a folder: {base}")
    started = time.time()
    library.discover(base)
    in_scope = [e for e in library.files.values()
                if (e["topic"] == args.only.split("\\")[0].split("/")[0] if args.only else True)]
    counts = collections.Counter(e["ext"] for e in in_scope)
    print("found:", ", ".join(f"{n} {ext}" for ext, n in sorted(counts.items())) or "nothing",
          f"({time.time() - started:.0f}s)")
    for warning in library.warnings[:10]:
        print("warning:", warning)

    if args.retry_failed:
        for err in library.dumps.glob("*.err"):
            err.unlink()
    if args.redump_old:
        for entry in in_scope:
            dump = library.dumps / f"{entry['sha']}.json"
            try:
                with open(dump, encoding="utf-8", errors="replace") as handle:
                    head = handle.read(600)
            except OSError:
                continue
            found = DUMP_V.search(head)
            if found is None or int(found.group(1)) < DUMP_VERSION:
                dump.unlink()
    todo = [dict(e, out=str(library.dumps / f"{e['sha']}.json")) for e in in_scope
            if e["kind"] != "text"
            and not (library.dumps / f"{e['sha']}.json").exists()
            and not (library.dumps / f"{e['sha']}.err").exists()]
    todo.sort(key=lambda e: (e["tier"], e["kind"], e["size"]))
    if args.limit:
        todo = todo[:args.limit]
    if not todo:
        print("nothing to dump")
        return
    if not args.hython:
        sys.exit("hython not found; set HFS or pass --hython")
    total = len(todo)
    print(f"dumping {total} files with {args.hython}")
    with open(library.out / "scan.log", "a", encoding="utf-8") as log:
        while todo:
            tier = todo[0]["tier"]
            chunk = [e for e in todo if e["tier"] == tier][:args.chunk]
            count, tail = run_chunk(args.hython, chunk, library.dumps, log)
            if count == 0:
                print("hython did not start a single file; last output:")
                print("\n".join(tail))
                sys.exit(1)
            todo = [e for e in todo
                    if not Path(e["out"]).exists()
                    and not Path(e["out"][:-5] + ".err").exists()]
            print(f"  tier {tier}: {total - len(todo)}/{total} done", flush=True)
    done = [e for e in in_scope if (library.dumps / f"{e['sha']}.json").exists()]
    failed = [e for e in in_scope if (library.dumps / f"{e['sha']}.err").exists()]
    print(f"dumped {len(done)}, failed {len(failed)}, {time.time() - started:.0f}s total")
    for entry in failed[:15]:
        reason = (library.dumps / f"{entry['sha']}.err").read_text(encoding="utf-8")
        print("  failed:", entry["src"], "|", reason.strip().splitlines()[-1][:160])


if __name__ == "__main__":
    main()
