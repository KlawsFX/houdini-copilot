"""Hardware limits: what this computer can simulate without running out of memory.

An AI that picks a Pyro resolution or a particle count blind can ask for more
memory than the machine has, and Houdini then freezes or crashes. This module
detects RAM, CPU cores and GPUs, turns them into safe limits (`budget`), words
them for the AI (`summary`) and for the Settings dialog (`report`), and offers
a `Watchdog` that notices when free memory is about to run out.

Pure standard library, no Qt, no `hou`. Nothing here raises to the caller: a
probe that fails yields None ("unknown").
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time

# Tunable estimates (all fields and solver overhead included).
BYTES_PER_VOXEL = 150      # per active Pyro voxel
BYTES_PER_PARTICLE = 400   # per FLIP / POP particle

SIM_FREE_FRACTION = 0.50   # one simulation may use this share of free RAM ...
SIM_TOTAL_FRACTION = 0.40  # ... and at most this share of total RAM
SIM_MIN_GB = 1.0

DRAFT_DIVISOR = 10
DRAFT_VOXELS_CAP = 8_000_000
DRAFT_PARTICLES_CAP = 4_000_000

ASSUMED_TOTAL_GB = 8.0     # when RAM cannot be read
ASSUMED_FREE_GB = 4.0

CRITICAL_MIN_GB = 1.5      # free RAM below max(this, CRITICAL_FRACTION * total)
CRITICAL_FRACTION = 0.06
CONFIRM_READINGS = 2       # consecutive critical readings before the watchdog trips

FREE_TTL = 20.0            # seconds free values stay cached
PROBE_TIMEOUT = 3.0        # seconds for any subprocess probe

_GB = 1024.0 ** 3


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run(cmd: list[str]) -> str | None:
    """stdout of a short command, or None on any failure."""
    try:
        res = subprocess.run(
            cmd, capture_output=True, text=True, timeout=PROBE_TIMEOUT,
            creationflags=_no_window())
        if res.returncode != 0:
            return None
        return res.stdout
    except Exception:
        return None


# ---------------------------------------------------------------- parsers

def parse_meminfo(text: str) -> tuple[float | None, float | None]:
    """(total_gb, available_gb) from /proc/meminfo text; MemAvailable wins."""
    vals: dict[str, int] = {}
    for line in text.splitlines():
        m = re.match(r"^(\w+):\s+(\d+)\s*kB", line)
        if m:
            vals[m.group(1)] = int(m.group(2))
    total = vals.get("MemTotal")
    if "MemAvailable" in vals:
        free = vals["MemAvailable"]
    elif total is not None and "MemFree" in vals:
        free = vals["MemFree"] + vals.get("Buffers", 0) + vals.get("Cached", 0)
    else:
        free = None
    to_gb = lambda kb: None if kb is None else kb * 1024 / _GB  # noqa: E731
    return to_gb(total), to_gb(free)


def parse_vm_stat(text: str) -> float | None:
    """Reclaimable memory in GB from macOS `vm_stat` output (free + inactive
    + speculative + purgeable pages), or None if it cannot be read."""
    m = re.search(r"page size of (\d+) bytes", text)
    page = int(m.group(1)) if m else 4096
    pages = 0
    found = False
    for key in ("Pages free", "Pages inactive", "Pages speculative",
                "Pages purgeable"):
        m = re.search(re.escape(key) + r":\s+(\d+)", text)
        if m:
            pages += int(m.group(1))
            found = True
    if not found:
        return None
    return pages * page / _GB


def parse_nvidia_smi(text: str) -> list[dict]:
    """GPUs from `nvidia-smi --query-gpu=name,memory.total,memory.free
    --format=csv,noheader,nounits` (MiB values)."""
    gpus: list[dict] = []
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        name = ",".join(parts[:-2]).strip()
        try:
            total = float(parts[-2]) / 1024.0
        except ValueError:
            continue
        try:
            free: float | None = float(parts[-1]) / 1024.0
        except ValueError:
            free = None
        gpus.append({"name": name, "vram_gb": total, "vram_free_gb": free})
    return gpus


# ----------------------------------------------------------------- probes

class _MemStatus(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _read_ram() -> tuple[float | None, float | None]:
    """(total_gb, free_gb) for this OS; None for anything unreadable."""
    try:
        if sys.platform == "win32":
            st = _MemStatus()
            st.dwLength = ctypes.sizeof(_MemStatus)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return None, None
            return st.ullTotalPhys / _GB, st.ullAvailPhys / _GB
        if sys.platform.startswith("linux"):
            with open("/proc/meminfo", "r", encoding="utf-8", errors="replace") as f:
                return parse_meminfo(f.read())
        if sys.platform == "darwin":
            total = None
            out = _run(["sysctl", "-n", "hw.memsize"])
            if out and out.strip().isdigit():
                total = int(out.strip()) / _GB
            vm = _run(["vm_stat"])
            return total, parse_vm_stat(vm) if vm else None
    except Exception:
        pass
    return None, None


def _read_gpus() -> list[dict]:
    try:
        if not shutil.which("nvidia-smi"):
            return []
        out = _run(["nvidia-smi", "--query-gpu=name,memory.total,memory.free",
                    "--format=csv,noheader,nounits"])
        return parse_nvidia_smi(out) if out else []
    except Exception:
        return []


def _read_cores() -> int | None:
    try:
        return os.cpu_count() or None
    except Exception:
        return None


def _os_name() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    return sys.platform


# ------------------------------------------------------------------ detect

_lock = threading.Lock()
_static: dict | None = None            # ram_total_gb, cores, gpus (name, vram_gb)
_free: dict | None = None              # ram_free_gb, gpu_free (list), at
_RESET = object()


def _clear_cache() -> None:
    """Forget cached facts (for tests)."""
    global _static, _free
    with _lock:
        _static = None
        _free = None


def detect(fresh: bool = False) -> dict:
    """Hardware facts. Static ones are cached for the process, free memory
    for FREE_TTL seconds unless `fresh`. Never raises."""
    global _static, _free
    try:
        with _lock:
            now = time.monotonic()
            if _static is None or _static.get("ram_total_gb") is None:
                total, free = _read_ram()
                gpus = _read_gpus()
                _static = {
                    "ram_total_gb": total, "cores": _read_cores(),
                    "gpus": [{"name": g["name"], "vram_gb": g["vram_gb"]}
                             for g in gpus]}
                _free = {"ram_free_gb": free, "at": now,
                         "gpu_free": [g["vram_free_gb"] for g in gpus]}
            elif fresh or _free is None or now - _free["at"] >= FREE_TTL:
                _total, free = _read_ram()
                gpus = _read_gpus()
                _free = {"ram_free_gb": free, "at": now,
                         "gpu_free": [g["vram_free_gb"] for g in gpus]}
            gpu_free = _free["gpu_free"]
            same = len(gpu_free) == len(_static["gpus"])
            gpus_out = []
            for i, g in enumerate(_static["gpus"]):
                gpus_out.append({
                    "name": g["name"], "vram_gb": g["vram_gb"],
                    "vram_free_gb": gpu_free[i] if same else None})
            return {
                "ram_total_gb": _static["ram_total_gb"],
                "ram_free_gb": _free["ram_free_gb"],
                "cores": _static["cores"], "gpus": gpus_out, "os": _os_name()}
    except Exception:
        return {"ram_total_gb": None, "ram_free_gb": None, "cores": None,
                "gpus": [], "os": _os_name()}


# ------------------------------------------------------------------ budget

def _sig2(n: float) -> int:
    """Round to two significant figures."""
    n = int(n)
    if n < 100:
        return max(n, 0)
    digits = len(str(n)) - 2
    return int(round(n, -digits))


def _num(v) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def budget(info: dict | None = None) -> dict:
    """Safe simulation limits for `info` (default: detect())."""
    info = detect() if info is None else info
    total = _num(info.get("ram_total_gb"))
    free = _num(info.get("ram_free_gb"))
    assumed = False
    if total is None and free is None:
        total, free, assumed = ASSUMED_TOTAL_GB, ASSUMED_FREE_GB, True
    elif total is None:
        total = free * 2
    elif free is None:
        free = total * 0.5
    sim = max(SIM_MIN_GB, min(SIM_FREE_FRACTION * free, SIM_TOTAL_FRACTION * total))
    sim_bytes = sim * 1e9  # decimal GB: slightly conservative
    voxels = sim_bytes / BYTES_PER_VOXEL
    parts = sim_bytes / BYTES_PER_PARTICLE

    vram = 0.0
    best = 0.0
    for g in info.get("gpus") or []:
        t = _num(g.get("vram_gb"))
        f = _num(g.get("vram_free_gb"))
        v = f if f is not None else t
        if v is not None and v > best:
            best = v
    vram = best
    return {
        "sim_ram_gb": sim,
        "pyro_voxels_max": _sig2(voxels),
        "pyro_voxels_draft": _sig2(min(voxels / DRAFT_DIVISOR, DRAFT_VOXELS_CAP)),
        "particles_max": _sig2(parts),
        "particles_draft": _sig2(min(parts / DRAFT_DIVISOR, DRAFT_PARTICLES_CAP)),
        "opencl_vram_gb": vram,
        "assumed": assumed,
    }


# ----------------------------------------------------------------- wording

def compact_count(n: float) -> str:
    """4000000 -> '4M', 1500000 -> '1.5M', 50000 -> '50k', 800 -> '800'."""
    n = float(n)
    for div, suffix in ((1e6, "M"), (1e3, "k")):
        if n >= div:
            v = n / div
            text = f"{v:.0f}" if v >= 10 else f"{v:.1f}".rstrip("0").rstrip(".")
            return text + suffix
    return f"{n:.0f}"


def _gb(v: float) -> str:
    return f"{v:.0f}" if v >= 10 else f"{v:.1f}".rstrip("0").rstrip(".")


def _short_gpu(name: str) -> str:
    for prefix in ("NVIDIA GeForce ", "NVIDIA "):
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def _best_gpu(info: dict) -> dict | None:
    gpus = [g for g in (info.get("gpus") or []) if _num(g.get("vram_gb")) is not None]
    return max(gpus, key=lambda g: g["vram_gb"]) if gpus else None


def _memory_line(info: dict) -> str | None:
    total, free = _num(info.get("ram_total_gb")), _num(info.get("ram_free_gb"))
    cores = info.get("cores")
    ram = []
    if total is not None:
        ram.append(f"{_gb(total)} GB RAM")
    if free is not None:
        ram.append(f"{_gb(free)} GB free")
    parts = []
    if ram:
        parts.append(", ".join(ram))
    if cores:
        parts.append(f"{cores} logical cores")
    return "; ".join(parts) if parts else None


def summary(info: dict | None = None) -> str:
    """Compact hardware block for the AI."""
    info = detect() if info is None else info
    b = budget(info)
    lines = ["[hardware]"]
    mem = _memory_line(info)
    if mem:
        lines.append(f"memory: {mem}")
    g = _best_gpu(info)
    if g:
        line = f"gpu: {_short_gpu(g['name'])}, {_gb(g['vram_gb'])} GB VRAM"
        if _num(g.get("vram_free_gb")) is not None:
            line += f" ({_gb(g['vram_free_gb'])} GB free)"
        lines.append(line)
    lines.append(f"one simulation may use about {_gb(b['sim_ram_gb'])} GB")
    lines.append(f"pyro: draft up to {compact_count(b['pyro_voxels_draft'])} voxels, "
                 f"never above {compact_count(b['pyro_voxels_max'])}")
    lines.append(f"particles (FLIP, POP): draft up to "
                 f"{compact_count(b['particles_draft'])}, "
                 f"never above {compact_count(b['particles_max'])}")
    if b["assumed"]:
        lines.append("hardware could not be read: these are conservative assumptions")
    lines.append("[/hardware]")
    return "\n".join(lines)


def report(info: dict | None = None) -> str:
    """Plain sentences for a Settings dialog."""
    info = detect() if info is None else info
    b = budget(info)
    out = []
    total, free = _num(info.get("ram_total_gb")), _num(info.get("ram_free_gb"))
    if total is None and free is None:
        out.append("Memory could not be read, so Copilot assumes a modest "
                   f"{_gb(ASSUMED_TOTAL_GB)} GB machine with "
                   f"{_gb(ASSUMED_FREE_GB)} GB free.")
    else:
        s = []
        if total is not None:
            s.append(f"This computer has {_gb(total)} GB of RAM")
            if free is not None:
                s[0] += f", {_gb(free)} GB of it free right now"
        else:
            s.append(f"About {_gb(free)} GB of RAM is free right now")
        out.append(s[0] + ".")
    if info.get("cores"):
        out.append(f"It has {info['cores']} logical CPU cores.")
    gpus = info.get("gpus") or []
    if gpus:
        for g in gpus:
            t = f"GPU: {_short_gpu(g['name'])} with {_gb(g['vram_gb'])} GB of VRAM"
            if _num(g.get("vram_free_gb")) is not None:
                t += f" ({_gb(g['vram_free_gb'])} GB free)"
            out.append(t + ".")
    else:
        out.append("No NVIDIA GPU was detected.")
    out.append(f"One simulation may use about {_gb(b['sim_ram_gb'])} GB of memory.")
    out.append(f"Pyro: drafts up to {compact_count(b['pyro_voxels_draft'])} voxels, "
               f"never above {compact_count(b['pyro_voxels_max'])}.")
    out.append("Particles (FLIP, POP): drafts up to "
               f"{compact_count(b['particles_draft'])}, "
               f"never above {compact_count(b['particles_max'])}.")
    if b["assumed"]:
        out.append("These limits are conservative assumptions.")
    return " ".join(out)


# ---------------------------------------------------------------- watchdog

def memory_critical(info: dict | None = None) -> bool:
    """True when free RAM is below max(CRITICAL_MIN_GB, 6% of total)."""
    try:
        info = detect() if info is None else info
        free = _num(info.get("ram_free_gb"))
        if free is None:
            return False
        total = _num(info.get("ram_total_gb")) or 0.0
        return free < max(CRITICAL_MIN_GB, CRITICAL_FRACTION * total)
    except Exception:
        return False


def _default_probe() -> bool:
    return memory_critical(detect(fresh=True))


class Watchdog:
    """Watches memory on a daemon thread while a simulation may be cooking.

    After CONFIRM_READINGS consecutive critical readings it calls
    `on_critical()` once (from the watchdog thread) and stops watching."""

    def __init__(self, on_critical, interval: float = 1.0, probe=None):
        self._on_critical = on_critical
        self._interval = interval
        self._probe = probe or _default_probe
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._tripped = False
        self._guard = threading.Lock()

    @property
    def tripped(self) -> bool:
        return self._tripped

    def start(self) -> None:
        with self._guard:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop = threading.Event()
            self._tripped = False
            self._thread = threading.Thread(
                target=self._run, args=(self._stop,),
                name="copilot-memory-watchdog", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._guard:
            self._stop.set()
            t = self._thread
        if t is not None and t is not threading.current_thread() and t.is_alive():
            t.join(timeout=1.0)

    def _run(self, stop: threading.Event) -> None:
        streak = 0
        while not stop.wait(self._interval):
            try:
                critical = bool(self._probe())
            except Exception:
                critical = False
            streak = streak + 1 if critical else 0
            if streak >= CONFIRM_READINGS:
                self._tripped = True
                try:
                    self._on_critical()
                except Exception:
                    pass
                return


# --------------------------------------------------------------- interrupt

def _is_windows() -> bool:
    return sys.platform == "win32"


def _foreground_is_self() -> bool:
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value == os.getpid()
    except Exception:
        return False


def interrupt_cook() -> bool:
    """Send one Escape key press, as a user would to interrupt a cook.
    Windows only, and only when this process owns the foreground window, so
    the key never reaches another application. True if the key was sent."""
    try:
        if not _is_windows() or not _foreground_is_self():
            return False
        user32 = ctypes.windll.user32
        vk_escape, key_up = 0x1B, 0x0002
        user32.keybd_event(vk_escape, 0, 0, 0)
        user32.keybd_event(vk_escape, 0, key_up, 0)
        return True
    except Exception:
        return False
