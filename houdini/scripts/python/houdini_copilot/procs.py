"""Processes, identified by their id AND start time because Windows reuses
ids: is one alive, and stop or pause it with everything it started.

Plain Python: no Houdini, no Qt.
"""

from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path


def _kernel():
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    return kernel


def _windows_start(pid: int) -> str | None:
    import ctypes
    from ctypes import wintypes

    kernel = _kernel()
    kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (
        ctypes.POINTER(wintypes.FILETIME),) * 4
    handle = kernel.OpenProcess(0x1000, False, pid)   # query limited information
    if not handle:
        return None
    try:
        code = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:
            return None                                # 259: still running
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return None
        return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
    finally:
        kernel.CloseHandle(handle)


def process_start(pid) -> str | None:
    """When the running process `pid` started (an opaque text), or None when
    no process with that id is running."""
    try:
        pid = int(pid)
        if pid <= 0:
            return None
        if os.name == "nt":
            return _windows_start(pid)
        if os.path.isdir("/proc/self"):
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            return None if fields[0] in ("Z", "X") else fields[19]
        done = subprocess.run(["ps", "-o", "stat=,lstart=", "-p", str(pid)],
                              capture_output=True, text=True, timeout=5)
        state, _, began = done.stdout.strip().partition(" ")
        return None if not began or state.startswith("Z") else began.strip()
    except Exception:
        return None


def identity(pid) -> dict:
    return {"pid": int(pid), "start": process_start(pid)}


def alive(who: dict | None) -> bool:
    """The very process `who` is still running, not another with its id."""
    if not who or not who.get("start"):
        return False
    return process_start(who.get("pid")) == who["start"]


def named(start: str) -> list[int]:
    """The ids of the running programs whose file name begins with `start`."""
    start = start.lower()
    try:
        if os.name == "nt":
            return [pid for pid, _parent, name in _windows_processes()
                    if name.lower().startswith(start)]
        done = subprocess.run(["ps", "-A", "-o", "pid=,comm="],
                              capture_output=True, text=True, timeout=10)
        rows = [line.split(None, 1) for line in done.stdout.splitlines()]
        return [int(pid) for pid, name in (r for r in rows if len(r) == 2)
                if name.rsplit("/", 1)[-1].lower().startswith(start)]
    except Exception:
        return []


def _windows_processes() -> list[tuple[int, int, str]]:
    """(pid, parent pid, file name) of every process."""
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD),
                    ("pid", wintypes.DWORD), ("heap", ctypes.c_void_p),
                    ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                    ("parent", wintypes.DWORD), ("priority", wintypes.LONG),
                    ("flags", wintypes.DWORD), ("name", ctypes.c_wchar * 260)]

    kernel = _kernel()
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(Entry))
    kernel.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(Entry))
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    found, entry = [], Entry(size=ctypes.sizeof(Entry))
    try:
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            found.append((entry.pid, entry.parent, entry.name))
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return found


def tree(who: dict) -> list[int]:
    """The ids of `who` and everything it started (Windows), newest last. A
    child is never older than its parent: an older one only has a reused id."""
    if not alive(who):
        return []
    children: dict = {}
    for pid, parent, _name in _windows_processes():
        children.setdefault(parent, []).append(pid)
    found, born = [who["pid"]], {who["pid"]: int(who["start"])}
    for parent in found:                      # grows while it is read
        for pid in children.get(parent, ()):
            began = process_start(pid)
            if pid not in born and began and int(began) >= born[parent]:
                born[pid] = int(began)
                found.append(pid)
    return found


def _windows_each(who: dict, access: int, action) -> None:
    kernel = _kernel()
    seen: set = set()
    for _pass in range(3):                    # one may start another meanwhile
        new = [pid for pid in tree(who) if pid not in seen]
        if not new:
            return
        for pid in reversed(new):             # children first
            seen.add(pid)
            handle = kernel.OpenProcess(access, False, pid)
            if handle:
                try:
                    action(handle)
                finally:
                    kernel.CloseHandle(handle)


def _signal_group(who: dict, number: int) -> None:
    if alive(who):
        try:
            os.killpg(who["pid"], number)      # started in a session of its own
        except OSError:
            pass


def kill_tree(who: dict) -> None:
    if os.name != "nt":
        return _signal_group(who, signal.SIGKILL)
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32")
    kernel.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _windows_each(who, 0x0001, lambda handle: kernel.TerminateProcess(handle, 1))


def pause_tree(who: dict, pause: bool = True) -> None:
    """Hold the processes where they are (they keep their memory), or let them
    go on."""
    if os.name != "nt":
        return _signal_group(who, signal.SIGSTOP if pause else signal.SIGCONT)
    import ctypes
    from ctypes import wintypes

    action = getattr(ctypes.WinDLL("ntdll"),
                     "NtSuspendProcess" if pause else "NtResumeProcess")
    action.argtypes = (wintypes.HANDLE,)
    _windows_each(who, 0x0800, action)


def usage(who: dict) -> tuple[float, float] | None:
    """(GB of memory held, seconds of processor time used) by `who` and
    everything it started; None when that cannot be read."""
    if not alive(who):
        return None
    try:
        if os.name == "nt":
            return _windows_usage(tree(who))
        done = subprocess.run(["ps", "-A", "-o", "pgid=,rss=,time="],
                              capture_output=True, text=True, timeout=10)
        held = seconds = 0.0
        for line in done.stdout.splitlines():
            group, kilobytes, clock = line.split()
            if int(group) == who["pid"]:
                held += int(kilobytes) / 1024 ** 2
                seconds += _clock_seconds(clock)
        return held, seconds
    except Exception:
        return None


def _clock_seconds(text: str) -> float:
    """ps time: [days-]hours:minutes:seconds, or minutes:seconds.hundredths."""
    days, _, clock = text.rpartition("-")
    total = 0.0
    for part in clock.split(":"):
        total = total * 60 + float(part)
    return total + 86400 * int(days or 0)


def _windows_usage(pids: list) -> tuple[float, float]:
    """Committed memory and processor time of these processes."""
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in (
                "peak_set", "set", "peak_paged", "paged", "peak_nonpaged",
                "nonpaged", "pagefile", "peak_pagefile", "private")]

    kernel = _kernel()
    kernel.K32GetProcessMemoryInfo.argtypes = (
        wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (
        ctypes.POINTER(wintypes.FILETIME),) * 4
    held = seconds = 0.0
    for pid in pids:
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            continue
        try:
            counters = Counters(cb=ctypes.sizeof(Counters))
            if kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(counters),
                                              counters.cb):
                held += counters.private
            times = [wintypes.FILETIME() for _ in range(4)]
            if kernel.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
                seconds += sum((t.dwHighDateTime << 32) | t.dwLowDateTime
                               for t in times[2:]) / 1e7    # kernel and user
        finally:
            kernel.CloseHandle(handle)
    return held / 1024 ** 3, seconds
