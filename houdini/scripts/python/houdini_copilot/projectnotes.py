"""Project notes: standing notes that belong to one project.

The user's global notes (runner.NOTES_PATH) apply everywhere. Project notes
sit next to the work: naming rules, units, shot conventions, where caches
go. They live in `<project>/.copilot/notes.md` and every chat opened in that
project reads them in addition to the global notes.

The project is `$JOB` when it points at a real folder (not the home folder
and not a drive root), otherwise the folder of the saved hip file. An unsaved
scene has no project. When the project folder cannot be written, the notes
are kept under the Copilot work folder instead, and stay there.

Pure Python; `hou` is only used to find $JOB and the hip file.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from . import runner

try:
    import hou
except ImportError:  # outside Houdini (tests)
    hou = None

FOLDER_NAME = ".copilot"
FILE_NAME = "notes.md"

TEMPLATE = """\
# Project notes

Notes for this project only. Every chat opened in this project reads them,
together with your global notes. Plain Markdown. Changes apply to new chats.

## Naming

## Units and scale

## Frame range and fps

## Where things are saved

## Do and do not
"""

# Projects whose own folder turned out to be read-only: path() keeps
# returning the fallback for them.
_fallback_projects: set[str] = set()


# ------------------------------------------------------------------ inputs
# The two functions below are the only places that ask Houdini. Tests
# replace them.

def _job() -> str:
    """The value of $JOB, or ''."""
    value = ""
    if hou is not None:
        try:
            value = hou.getenv("JOB") or ""
        except Exception:
            value = ""
    return value or os.environ.get("JOB", "")


def _hip() -> str:
    """The saved hip file, or '' for an unsaved scene."""
    if hou is None:
        return ""
    try:
        if hou.hipFile.isNewFile():
            return ""
        return hou.hipFile.path() or ""
    except Exception:
        return ""


# ----------------------------------------------------------------- project

def _same(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _usable(folder: Path) -> bool:
    """A real folder that is not the home folder and not a drive root."""
    try:
        if not folder.is_dir():
            return False
        if folder.parent == folder:      # a drive root
            return False
        if _same(folder, Path.home()):
            return False
    except OSError:
        return False
    return True


def project_dir() -> Path | None:
    job = _job().strip()
    if job:
        folder = Path(job)
        if _usable(folder):
            return folder
    hip = _hip().strip()
    if hip:
        folder = Path(hip).parent
        if _usable(folder):
            return folder
    return None


def _key(project: Path) -> str:
    return os.path.normcase(os.path.abspath(project))


def _fallback(project: Path) -> Path:
    digest = hashlib.sha1(_key(project).encode("utf-8")).hexdigest()[:12]
    return runner.WORK_DIR / "projects" / f"{digest}.md"


def _writable(project: Path) -> bool:
    """Whether notes.md can be created in the project's own folder."""
    folder = project / FOLDER_NAME
    probe_in = folder if folder.is_dir() else project
    probe = probe_in / f".copilot-write-test-{os.getpid()}"
    try:
        probe.write_text("", encoding="utf-8")
        probe.unlink()
    except OSError:
        return False
    return True


def path() -> Path | None:
    project = project_dir()
    if project is None:
        return None
    key = _key(project)
    if key in _fallback_projects:
        return _fallback(project)
    own = project / FOLDER_NAME / FILE_NAME
    if own.is_file() or _writable(project):
        return own
    _fallback_projects.add(key)
    return _fallback(project)


# ------------------------------------------------------------------- notes

def _is_template(text: str) -> bool:
    return text.split() == TEMPLATE.split()


def read(limit: int | None = None) -> str:
    """The notes text, '' when there are none or only the template.
    Only reads: it never probes or writes into the project folder."""
    project = project_dir()
    if project is None:
        return ""
    target = project / FOLDER_NAME / FILE_NAME
    if not target.is_file():
        target = _fallback(project)
    try:
        text = target.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    if not text or _is_template(text):
        return ""
    limit = runner.NOTES_LIMIT if limit is None else limit
    if len(text) > limit:
        text = text[:limit] + "\n\n(notes truncated)"
    return text


def ensure() -> Path | None:
    """Create the notes file with the template when it is missing and
    return its path, so the panel can open it in the user's editor."""
    target = path()
    if target is None:
        return None
    if target.exists():
        return target
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(TEMPLATE, encoding="utf-8")
        return target
    except OSError:
        project = project_dir()
        if project is None:
            return None
        _fallback_projects.add(_key(project))
        target = _fallback(project)
        if target.exists():
            return target
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(TEMPLATE, encoding="utf-8")
        except OSError:
            return None
        return target


def _name(project: Path) -> str:
    return project.name or str(project)


def label() -> str:
    project = project_dir()
    if project is None:
        return "No project (save the scene first)"
    return f"Project notes: {_name(project)}"


def block() -> str:
    """The text added to the assistant's context: a header with the project
    folder name (never the full path), then the notes. '' when no notes."""
    project = project_dir()
    if project is None:
        return ""
    text = read()
    if not text:
        return ""
    return f"[project] {_name(project)}\n{text}"
