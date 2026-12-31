"""One Build turn of the panel without the window (tools/build.py).

    python tools/build.py scene.hip "what to build"
    python tools/build.py scene.hip brief.md --attach photo.jpg --minutes 90
    python tools/build.py scene.hip "now warmer" --resume

The same tools, playbooks and rules as the panel. The scene is opened (or
started at that path), saved every few minutes and at the end; a copy of it as
it was goes to <name>.copilot/, with the chat. While the build runs, a line
written into <name>.copilot/note.txt reaches it as a note from you.

To run it on the job list, with a turn when memory is free and a record that
survives a restart, start it with start_job: command = [python, build.py,
scene, brief], outputs = [the scene].

Plain Python: no Houdini, no Qt.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from . import headless, playbooks, routing, runner, turns

SAVE_EVERY = 300.0
NOTE_POLL = 2.0
MEMORY_POLL = 15.0
BEGIN = "Build it now. Do not show a plan first or ask anything."
TRUSTED = "from houdini_copilot import guard\nimport hou\n"


def arguments(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="build.py", description="One Build turn of Houdini Copilot "
                                     "without the window.")
    parser.add_argument("scene", type=Path, help="the .hip to open or start")
    parser.add_argument("brief", help="what to build, or a .md or .txt file with it")
    parser.add_argument("--attach", nargs="*", default=[], type=Path,
                        help="reference pictures")
    parser.add_argument("--resume", action="store_true",
                        help="go on with the chat of the last build of this scene")
    parser.add_argument("--minutes", type=float, default=60.0, help="time limit")
    parser.add_argument("--model", default="", help="default: chosen from the brief")
    parser.add_argument("--save-as", type=Path, help="save here, leave the scene as it is")
    return parser.parse_args(argv)


def brief_text(brief: str) -> str:
    if brief.lower().endswith((".md", ".txt")) and os.path.isfile(brief):
        return Path(brief).read_text(encoding="utf-8")
    return brief


def wait_for_memory(say=print, poll: float = MEMORY_POLL) -> None:
    """A build may start a simulation and a render: not with memory short."""
    told = False
    while True:
        free, commit, total = turns.memory()
        low = turns.lowest(free, commit)
        if low is None or low >= turns.keep_gb(total):
            return
        if not told:
            say(f"waiting for memory: {turns.describe(free, commit)}")
            told = True
        time.sleep(poll)


def prompt_text(context: str, brief: str, attach: list[Path]) -> str:
    hint, _topics = playbooks.hint_block("build", brief)
    references = ""
    if attach:
        references = "Reference pictures, open each with look_at before building:\n" + "\n".join(
            p.resolve().as_posix() for p in attach)
    return "\n\n".join(p for p in (context, hint, brief, references, BEGIN) if p)


def save(houdini, path: Path, timeout: float) -> None:
    houdini.value(TRUSTED + "with guard.trusted():\n"
                  f"    hou.hipFile.save({path.as_posix()!r}, save_to_recent_files=False)",
                  timeout=timeout)


def open_scene(houdini, scene: Path) -> None:
    if scene.is_file():
        houdini.value(TRUSTED + "with guard.trusted():\n"
                      f"    hou.hipFile.load({scene.as_posix()!r}, suppress_save_prompt=True, "
                      "ignore_load_warnings=True)", timeout=900)
    else:
        scene.parent.mkdir(parents=True, exist_ok=True)
        save(houdini, scene, 300)


def _notes(folder: Path, send, done: threading.Event) -> None:
    """Forward what is written into note.txt while the build runs."""
    note = folder / "note.txt"
    seen = note.read_text(encoding="utf-8", errors="replace") if note.is_file() else ""
    while not done.wait(NOTE_POLL):
        try:
            now = note.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        new = now[len(seen):] if now.startswith(seen) else now
        if new.strip():
            seen = now
            send(f"A note from me while you work:\n{new.strip()}")


def turn(command: list[str], first: str, log: Path, folder: Path, houdini,
         scene: Path, minutes: float, say=print) -> dict:
    """Run the CLI to its result. Returns {"result", "tools", "errors", "late"}."""
    out = {"result": None, "tools": 0, "errors": 0, "late": False}
    lock = threading.Lock()
    with (folder / "cli.err").open("wb") as errors:
        process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=errors, cwd=str(runner.WORK_DIR),
            env=runner.clean_env(dict(os.environ)),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def send(text: str) -> None:
        with lock:
            try:
                process.stdin.write(runner.user_message([{"type": "text", "text": text}]))
                process.stdin.flush()
            except (OSError, ValueError):
                pass                        # it has just ended

    done = threading.Event()
    send(first)

    def read() -> None:
        parser = runner.StreamParser()
        names = {}
        with log.open("ab") as keep:
            for line in process.stdout:
                keep.write(line)
                keep.flush()
                for event in parser.feed(line):
                    if event["kind"] == "tool_start":
                        names[event["id"]] = event["name"]
                    elif event["kind"] == "tool_end":
                        out["tools"] += 1
                        out["errors"] += bool(event["is_error"])
                        say(f"  {'error' if event['is_error'] else 'ok':5} "
                            f"{names.get(event['id'], '?')}")
                    elif event["kind"] == "result":
                        out["result"] = event
                        with lock:          # notes already sent still get an answer
                            process.stdin.close()

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    threading.Thread(target=_notes, args=(folder, send, done), daemon=True).start()
    began = saved = time.time()
    while process.poll() is None:
        time.sleep(1.0)
        if time.time() - saved > SAVE_EVERY:
            saved = time.time()
            try:
                save(houdini, scene, 45)    # the work is safe while it grows
            except Exception as exc:
                say(f"autosave skipped: {str(exc)[:100]}")
        if time.time() - began > minutes * 60:
            out["late"] = True
            process.kill()
            break
    done.set()
    process.wait(timeout=60)
    reader.join(timeout=30)
    with lock:
        if not process.stdin.closed:
            try:
                process.stdin.close()
            except OSError:
                pass
    process.stdout.close()
    return out


def main(argv=None, say=print) -> int:
    args = arguments(argv)
    brief = brief_text(args.brief)
    scene = args.scene.resolve()
    target = (args.save_as or scene).resolve()
    missing = [str(p) for p in args.attach if not p.is_file()]
    mcp, claude = runner.find_mcp_command(), runner.find_claude()
    if mcp is None or claude is None or missing:
        say("Attachment not found: " + ", ".join(missing) if missing else
            "The Claude Code CLI is not on PATH." if claude is None else
            "The Houdini tool server is missing: run install.py.")
        return 2
    folder = scene.with_name(scene.stem + ".copilot")
    folder.mkdir(parents=True, exist_ok=True)
    session_file = folder / "session"
    resume = args.resume and session_file.is_file()
    session = session_file.read_text().strip() if resume else str(uuid.uuid4())
    if scene.is_file() and not resume:
        before = folder / f"before-{time.strftime('%Y%m%d-%H%M%S')}{scene.suffix}"
        shutil.copy2(scene, before)
        say(f"The scene as it was: {before}")
    wait_for_memory(say)
    with headless.Houdini() as houdini:
        open_scene(houdini, scene)
        context = houdini.value("from houdini_copilot import context",
                                "context.context_block('build')")
        notes = houdini.value("from houdini_copilot import projectnotes",
                              "projectnotes.block()") or ""
        config = runner.write_mcp_config(houdini.port, mcp)
        model = args.model or routing.pick("build", brief, images=len(args.attach)).model
        command = claude + runner.build_args(
            "build", config, session, resume, model, notes, stream_input=True)
        session_file.write_text(session)
        log = folder / f"{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
        say(f"Building with {model}. Notes: write into {folder / 'note.txt'}")
        began = time.time()
        out = turn(command, prompt_text(context, brief, args.attach), log, folder,
                   houdini, target, args.minutes, say)
        save(houdini, target, 600)
    result = out["result"] or {}
    say(f"{(time.time() - began) / 60:.1f} min, {out['tools']} tool calls, "
        f"{out['errors']} errors, saved {target}")
    if out["late"]:
        say(f"Stopped at the time limit of {args.minutes:.0f} min; go on with --resume.")
        return 3
    say(result.get("text") or f"No reply. See {folder / 'cli.err'} and {log}.")
    return 0 if result and not result.get("is_error") else 1
