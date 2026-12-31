"""Golden tasks: the real model drives a real Houdini, and the result is scored.

    .venv/Scripts/python.exe tests/run_evals.py                  quick tasks
    .venv/Scripts/python.exe tests/run_evals.py --slow            plus simulations
    .venv/Scripts/python.exe tests/run_evals.py --library         with your indexed library
    .venv/Scripts/python.exe tests/run_evals.py --only staircase,copy_boxes
    .venv/Scripts/python.exe tests/run_evals.py --list

Each task in tests/evals/tasks.json is a prompt plus checks on the scene the
model leaves behind (helpers in tests/evals/prelude.py). The Claude CLI gets
exactly the panel's arguments; Houdini is a windowless hython on its own port.
Needs a signed-in CLI and uses your quota. Results, a report and each task's
scene and preview images go to out/evals/<run>/; out/evals/history.jsonl keeps every run so a
task that used to pass and now fails is called out.

A turn that never really ran (an account limit, no result from the CLI, a CLI
error before any tool call) is marked skipped, not failed: it says nothing
about the copilot, so it stays out of pass rates and regressions. --repeat N
runs every task N times, each in a fresh scene, and reports passes out of runs.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REAL_HOME = Path(os.environ.get("HOUDINI_COPILOT_HOME") or Path.home() / ".houdini_copilot")
os.environ["HOUDINI_COPILOT_HOME"] = tempfile.mkdtemp()  # keep the user's chats out of it
# The library is off unless asked for, so plain runs stay comparable.
os.environ["HOUDINI_COPILOT_LIBRARY"] = str(
    REAL_HOME / "library" / ("library.db" if "--library" in sys.argv else "off.db"))
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tests"))

import headless  # noqa: E402
from houdini_copilot import playbooks, policy, routing, runner  # noqa: E402

EVALS = ROOT / "tests" / "evals"
OUT = ROOT / "out" / "evals"
PRELUDE = (EVALS / "prelude.py").read_text(encoding="utf-8")


def in_houdini(houdini, call: str, timeout: float = 600.0):
    """Evaluate one prelude call inside Houdini and return its value."""
    code = f"_ns = {{}}\nexec(compile({PRELUDE!r}, 'prelude', 'exec'), _ns)\n_out = eval({call!r}, _ns)"
    return houdini.value(code, "_out", timeout)


def run_python(houdini, code: str, expression: str = "1"):
    return houdini.value(code, expression)


def turn(houdini, mode: str, prompt: str, model: str, notes: str, timeout: float,
         extra: str = "") -> dict:
    """`extra` goes between the context and the prompt, as the panel's
    [hardware] block does."""
    extra = "\n\n" + extra if extra else ""
    context = run_python(houdini, "from houdini_copilot import context",
                         f"context.context_block({mode!r})")
    config = runner.write_mcp_config(houdini.port, runner.find_mcp_command())
    args = runner.find_claude() + runner.build_args(
        mode, config, str(uuid.uuid4()), False, model, notes)
    try:
        done = subprocess.run(
            args, input=(context + extra + "\n\n" + prompt).encode("utf-8"),
            capture_output=True,
            cwd=str(runner.WORK_DIR), env=runner.clean_env(dict(os.environ)), timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return {"tools": [], "result": None, "problem": f"timed out after {timeout:.0f}s",
                "timed_out": True}
    parser = runner.StreamParser()
    events = parser.feed(done.stdout) + parser.flush()
    names = {e["id"]: e["name"] for e in events if e["kind"] == "tool_start"}
    out = {"tools": [[names.get(e["id"], "?").split("__")[-1], bool(e["is_error"])]
                     for e in events if e["kind"] == "tool_end"],
           "result": next((e for e in events if e["kind"] == "result"), None),
           # How often the turn gate sent the model back to measure its model;
           # the reply is the last one, the tools are all of them.
           "gated": sum(e["kind"] == "gate" for e in events),
           # Which playbooks the model read: a failed look task usually
           # starts with one it skipped.
           "playbooks": [str(e["input"].get("topic") or "") for e in events
                         if e["kind"] == "tool_start"
                         and e["name"].endswith("houdini_playbook")]}
    if out["result"] is None:
        out["problem"] = done.stderr.decode("utf-8", "replace")[-300:] or "no result from the CLI"
    return out


EVAL_TMP = (Path(tempfile.gettempdir()) / "copilot_evals").as_posix()

# A short reply like these means the account stopped the turn, not the work:
# "You've hit your session limit · resets 2:30pm".
LIMIT_REPLY = re.compile(
    r"hit your (\w+ )?limit|(session|usage|weekly|rate) limit|limit reached"
    r"|credit balance is too low|overloaded_error|resets \d", re.I)


def infra_problem(out: dict) -> str:
    """Why this turn says nothing about the copilot's quality, or "" when it
    really ran. A timeout is a real failure: the model was working."""
    if out.get("timed_out"):
        return ""
    result = out.get("result")
    reply = (result or {}).get("text") or ""
    if len(reply) < 300 and LIMIT_REPLY.search(reply):
        return "account limit: " + " ".join(reply.split())[:120]
    if not out.get("tools"):
        if result is None:
            return "no result from the CLI: " + (out.get("problem") or "")[-120:].strip()
        if result.get("is_error"):
            return "the CLI reported an error before any tool call"
    return ""


def load_tasks() -> list[dict]:
    """Every task file: tasks.json first, then tasks_*.json (one per area)."""
    tasks = []
    for path in [EVALS / "tasks.json"] + sorted(EVALS.glob("tasks_*.json")):
        text = path.read_text(encoding="utf-8")
        # Tasks that write files name them under {EVAL_TMP}.
        text = text.replace("{EVAL_TMP}", EVAL_TMP)
        tasks += json.loads(text)
    return tasks


def source(lines) -> str:
    return "\n".join(lines) if isinstance(lines, list) else (lines or "")


def run_task(houdini, task: dict, model: str, notes: str, scene_path: Path,
             self_check: bool = False) -> dict:
    mode = task["mode"]
    run_python(houdini, "from houdini_copilot import guard\nwith guard.trusted():\n"
                        "    hou.hipFile.clear(suppress_save_prompt=True)\nhou.setFrame(1)")
    if task.get("setup"):
        run_python(houdini, source(task["setup"]))
    before = in_houdini(houdini, "snapshot()")
    started = time.time()
    hinted: list[str] = []
    if self_check:  # the reference solution stands in for the model
        if task["solution"]:
            run_python(houdini, source(task["solution"]))
        out = {"tools": [], "result": {"text": "", "is_error": False, "turns": 0,
                                       "cost_usd": 0.0}}
        task = dict(task, reply_has=(), reply_lacks=(), uses=())
    else:
        prompt = task["prompt"]
        if model == routing.AUTO:    # as the panel does on a first message
            model = routing.pick(mode, prompt).model
        # The [playbooks] line the panel adds after [hardware] (panel.py).
        hint, hinted = playbooks.hint_block(mode, prompt)
        extra = "\n\n".join(part for part in (task.get("hardware", ""), hint) if part)
        if mode == policy.BUILD and not task.get("plan_first"):
            # Build asks before large builds; a golden task has nobody to answer.
            prompt += "\n\nBuild it now. Do not show a plan first or ask anything."
        out = turn(houdini, mode, prompt, model, notes,
                   1500 if task.get("slow") else 700, extra)
    result = out["result"]
    reply = result["text"] if result else ""
    infra = "" if self_check else infra_problem(out)
    checks = [["the turn finished", bool(result) and not result["is_error"],
               out.get("problem", "")]]
    used = {name for name, _ in out["tools"]}
    checks.append(["no file operations", not used & policy.FILE_OPS,
                   ", ".join(sorted(used & policy.FILE_OPS))])
    try:
        if mode != policy.BUILD:
            checks.append([f"{mode.capitalize()} left the scene untouched",
                           in_houdini(houdini, "snapshot()") == before, ""])
        elif not task.get("allow_errors"):
            bad = in_houdini(houdini, "errors()")
            checks.append(["no node has an error", not bad, ", ".join(bad[:4])])
        for pattern in task.get("uses", ()):
            checks.append([f"used a tool matching /{pattern}/",
                           any(re.search(pattern, name) for name in used), ""])
        for pattern in task.get("reply_has", ()):
            checks.append([f"reply mentions /{pattern}/",
                           bool(re.search(pattern, reply, re.I)), ""])
        for pattern in task.get("reply_lacks", ()):
            checks.append([f"reply does not give away /{pattern}/",
                           not re.search(pattern, reply, re.I), ""])
        checks += in_houdini(houdini, f"run_checks({task['checks']!r})")
        run_python(houdini, "from houdini_copilot import guard\nhou.setFrame(1)\n"
                            f"with guard.trusted():\n    hou.hipFile.save({str(scene_path)!r}, "
                            "save_to_recent_files=False)")
    except Exception as exc:
        checks.append(["Houdini answered the checks", False, str(exc)[:200]])
    return {
        "id": task["id"], "mode": mode, "model": model,
        "passed": all(c[1] for c in checks) and not infra,
        "infra": infra,
        "checks": checks, "seconds": round(time.time() - started),
        "tool_calls": len(out["tools"]), "tool_errors": sum(1 for _, bad in out["tools"] if bad),
        "turns": result["turns"] if result else 0,
        "cost_usd": round(result["cost_usd"], 4) if result else 0.0,
        "tools": [name for name, _ in out["tools"]],
        "playbooks": out.get("playbooks", []),
        "hinted": hinted,
        # Times the turn gate sent the model back (0 in a self-check).
        "gated": out.get("gated", 0),
        "reply": " ".join(reply.split())[:1500],
    }


def render_previews(folder: Path) -> list[str]:
    """Preview images for every scene in a run folder, one short hython each."""
    env = {k: v for k, v in os.environ.items() if k.upper() != "HOME"}
    ranges = {t["id"]: t.get("preview_range", [1, 1, 1])
              for t in load_tasks()}
    for scene in sorted(folder.glob("*.hip")):
        frames = ranges.get(re.sub(r"-\d+$", "", scene.stem), [1, 1, 1])
        try:
            subprocess.run(
                [headless.find_hython(), str(EVALS / "preview.py"), str(scene),
                 *(str(v) for v in frames)], env=env, capture_output=True, timeout=600,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (subprocess.TimeoutExpired, OSError) as exc:
            print(f"preview of {scene.name} failed: {exc}")
    return sorted(p.name for p in folder.glob("*.jpg"))


def tally(results: list[dict]) -> dict[str, dict]:
    """Per task, in run order: passes, real runs and skipped runs (the turn
    never ran, see infra_problem) with why."""
    out: dict[str, dict] = {}
    for item in results:
        row = out.setdefault(item["id"], {"passed": 0, "runs": 0, "skipped": []})
        if item.get("infra"):
            row["skipped"].append(item["infra"])
        else:
            row["runs"] += 1
            row["passed"] += bool(item["passed"])
    return out


def history_entry(run: str, model: str, results: list[dict]) -> dict:
    """One history.jsonl line. `tasks` keeps its old meaning, every real run
    passed, so older lines and newer ones read the same; a task that was only
    skipped is null there. `runs` (passes and runs, written only when a task
    ran more than once) and `skipped` are added beside it."""
    rows = tally(results)
    entry = {"run": run, "model": model,
             "tasks": {t: (r["passed"] == r["runs"] if r["runs"] else None)
                       for t, r in rows.items()}}
    if any(r["runs"] > 1 for r in rows.values()):
        entry["runs"] = {t: [r["passed"], r["runs"]] for t, r in rows.items() if r["runs"]}
    skipped = {t: r["skipped"][0] for t, r in rows.items() if r["skipped"] and not r["runs"]}
    if skipped:
        entry["skipped"] = skipped
    return entry


def previous_results(lines, model: str) -> dict:
    """Each task's latest real result for this model (True: every run
    passed). A run where the task was skipped is passed over."""
    latest: dict[str, bool] = {}
    for line in lines:
        if not line.strip():
            continue
        entry = json.loads(line)
        if entry.get("model") != model:
            continue
        for task, passed in entry.get("tasks", {}).items():
            if passed is not None:
                latest[task] = bool(passed)
    return latest


def previous_run(model: str) -> dict:
    history = OUT / "history.jsonl"
    if not history.exists():
        return {}
    return previous_results(history.read_text(encoding="utf-8").splitlines(), model)


def write_report(folder: Path, model: str, results: list[dict], before: dict,
                 images: list[str]) -> str:
    rows = tally(results)
    ran = {t: r for t, r in rows.items() if r["runs"]}
    passed = sum(r["passed"] == r["runs"] for r in ran.values())
    skipped = [t for t, r in rows.items() if r["skipped"]]
    real = [r for r in results if not r.get("infra")]
    lines = [f"# Copilot evals: {model}, {time.strftime('%Y-%m-%d %H:%M')}", "",
             f"{passed} of {len(ran)} tasks passed, "
             f"{sum(r['seconds'] for r in results) / 60:.0f} min, "
             f"${sum(r['cost_usd'] for r in results):.2f} API-equivalent", ""]
    if any(r["runs"] > 1 for r in ran.values()):
        lines[-2] += (f"; {sum(r['passed'] for r in ran.values())} of "
                      f"{sum(r['runs'] for r in ran.values())} runs passed")
    if skipped:
        lines[-2] += (f". {len(skipped)} skipped: the turn never really ran "
                      f"(not counted, see below)")
    lines += ["| Task | Result | Time | Tool calls (errors) | Change |", "|---|---|---|---|---|"]
    for task_id, row in rows.items():
        runs = [r for r in real if r["id"] == task_id]
        if not runs:
            lines.append(f"| {task_id} | SKIPPED | | | |")
            continue
        good, total = row["passed"], row["runs"]
        state = "PASS" if good == total else "FAIL"
        if total > 1:
            state += f" {good}/{total}"
        if row["skipped"]:
            state += f" (+{len(row['skipped'])} skipped)"
        was = before.get(task_id)
        change = "" if was is None else ("" if was == (good == total)
                                         else ("fixed" if not was else "REGRESSED"))
        lines.append(f"| {task_id} | {state} | {sum(r['seconds'] for r in runs) // len(runs)}s "
                     f"| {sum(r['tool_calls'] for r in runs) // len(runs)} "
                     f"({sum(r['tool_errors'] for r in runs)}) | {change} |")
    failed = [r for r in real if not r["passed"]]
    if failed:
        lines += ["", "## Failures", ""]
        for item in failed:
            lines.append(f"**{item['id']}**")
            lines += [f"- {name}{': ' + detail if detail else ''}"
                      for name, ok, detail in item["checks"] if not ok]
            lines += [f"- reply: {item['reply'][:300]}", ""]
    infra = [r for r in results if r.get("infra")]
    if infra:
        lines += ["", "## Skipped (not counted)", ""]
        lines += [f"- {item['id']}: {item['infra']}" for item in infra]
    text = "\n".join(lines)
    previews = ["", "## Previews", ""] + [f"![{name}]({name})" for name in images]
    (folder / "report.md").write_text(
        "\n".join(lines + (previews if images else [])), encoding="utf-8")
    (folder / "results.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    with open(OUT / "history.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(history_entry(folder.name, model, results)) + "\n")
    return text


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", default="sonnet",
                        help="a Claude model alias, or auto: the model the panel's "
                             "Auto would pick for each task")
    parser.add_argument("--only", help="comma-separated task ids")
    parser.add_argument("--slow", action="store_true", help="include the simulation tasks")
    parser.add_argument("--repeat", type=int, default=1, help="run every task this many times, each in a fresh scene; "
                             "the report gives passes out of runs")
    parser.add_argument("--notes", action="store_true",
                        help="include your assistant notes, as the panel does")
    parser.add_argument("--library", action="store_true",
                        help="give the model your indexed library and add the library tasks")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--preview", metavar="RUN_FOLDER",
                        help="only render preview images for an existing run")
    parser.add_argument("--self-check", action="store_true",
                        help="no model: run each task's reference solution through its checks")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be 1 or more")

    if args.preview:
        images = render_previews(Path(args.preview).resolve())
        print(f"{len(images)} preview images in {Path(args.preview).resolve()}")
        return
    tasks = load_tasks()
    if args.only:
        wanted = args.only.split(",")
        tasks = [t for t in tasks if t["id"] in wanted]
    else:
        tasks = [t for t in tasks if (args.slow or not t.get("slow"))
                 and (args.library or args.self_check or not t.get("library"))]
    if args.list or not tasks:
        for task in tasks:
            auto = routing.pick(task["mode"], task["prompt"]).model
            print(f"{task['id']:22} {task['mode']:6} {auto:7}{'slow ' if task.get('slow') else ''}"
                  f"{task['prompt'][:70]}")
        return
    if args.self_check:
        tasks = [t for t in tasks if "solution" in t]
        failed = 0
        with headless.Houdini() as houdini, tempfile.TemporaryDirectory() as scratch:
            for task in tasks:
                item = run_task(houdini, task, "", "", Path(scratch) / "scene.hip", True)
                failed += not item["passed"]
                print(f"{'PASS' if item['passed'] else 'FAIL'}  {task['id']}")
                for name, ok, detail in item["checks"]:
                    if not ok:
                        print(f"      {name}{': ' + detail if detail else ''}")
        sys.exit(1 if failed else 0)
    if runner.find_claude() is None:
        sys.exit("Claude CLI not found")
    notes = ""
    if args.notes and (REAL_HOME / "notes.md").exists():
        notes = (REAL_HOME / "notes.md").read_text(encoding="utf-8")
    folder = OUT / f"{time.strftime('%Y%m%d-%H%M%S')}-{args.model}"
    folder.mkdir(parents=True)
    before = previous_run(args.model)
    results = []
    try:
        with headless.Houdini() as houdini:
            for task in tasks:
                for attempt in range(args.repeat):
                    suffix = f"-{attempt + 1}" if args.repeat > 1 else ""
                    item = run_task(houdini, task, args.model, notes,
                                    folder / f"{task['id']}{suffix}.hip")
                    results.append(item)
                    # Kept as it goes: a run that dies keeps what it measured.
                    with open(folder / "results.jsonl", "a", encoding="utf-8") as handle:
                        handle.write(json.dumps(item) + "\n")
                    state = "SKIP" if item["infra"] else ("PASS" if item["passed"] else "FAIL")
                    print(f"{state}  {task['id']}{suffix}  "
                          f"{item['seconds']}s  {item['tool_calls']} tool calls  "
                          f"{item['model']}  ${item['cost_usd']:.2f}"
                          f"{'  (' + item['infra'] + ')' if item['infra'] else ''}", flush=True)
    except Exception as exc:        # Houdini went away: report what there is
        print(f"the run stopped early: {str(exc)[:200]}", flush=True)
        if not results:
            raise
    images = render_previews(folder)
    print()
    print(write_report(folder, args.model, results, before, images))
    print(f"\n{len(images)} preview images")
    print(f"\nreport and scenes: {folder}")
    real = [r for r in results if not r["infra"]]
    sys.exit(0 if real and all(r["passed"] for r in real) else 1)


if __name__ == "__main__":
    main()
