"""Tests for houdini_copilot.hardware (no Houdini, no Qt, no real key presses)."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

from houdini_copilot import hardware as hw  # noqa: E402

BIG = {"ram_total_gb": 64.0, "ram_free_gb": 40.0, "cores": 16, "os": "windows",
       "gpus": [{"name": "NVIDIA GeForce RTX 2080 Ti", "vram_gb": 11.0,
                 "vram_free_gb": 9.0}]}


class Budget(unittest.TestCase):
    def test_known_machine(self):
        b = hw.budget(BIG)
        self.assertEqual(b["sim_ram_gb"], 20.0)  # min(50% of 40, 40% of 64)
        self.assertEqual(b["pyro_voxels_max"], 130_000_000)
        self.assertEqual(b["particles_max"], 50_000_000)
        self.assertEqual(b["pyro_voxels_draft"], 8_000_000)   # capped
        self.assertEqual(b["particles_draft"], 4_000_000)     # capped
        self.assertEqual(b["opencl_vram_gb"], 9.0)
        self.assertFalse(b["assumed"])

    def test_total_ram_is_the_limit(self):
        b = hw.budget({"ram_total_gb": 16.0, "ram_free_gb": 15.0, "gpus": []})
        self.assertAlmostEqual(b["sim_ram_gb"], 6.4)

    def test_draft_under_cap(self):
        b = hw.budget({"ram_total_gb": 16.0, "ram_free_gb": 8.0, "gpus": []})
        self.assertAlmostEqual(b["sim_ram_gb"], 4.0)
        self.assertEqual(b["pyro_voxels_max"], 27_000_000)
        self.assertEqual(b["pyro_voxels_draft"], 2_700_000)
        self.assertEqual(b["particles_draft"], 1_000_000)

    def test_minimum(self):
        b = hw.budget({"ram_total_gb": 2.0, "ram_free_gb": 0.5, "gpus": []})
        self.assertEqual(b["sim_ram_gb"], 1.0)

    def test_assumed(self):
        b = hw.budget({"ram_total_gb": None, "ram_free_gb": None, "gpus": []})
        self.assertTrue(b["assumed"])
        self.assertEqual(b["sim_ram_gb"], 2.0)  # min(50% of 4, 40% of 8)
        self.assertEqual(b["opencl_vram_gb"], 0.0)

    def test_vram_fallbacks(self):
        gpu = {"name": "x", "vram_gb": 8.0, "vram_free_gb": None}
        self.assertEqual(hw.budget({"ram_total_gb": 8, "ram_free_gb": 4,
                                    "gpus": [gpu]})["opencl_vram_gb"], 8.0)
        two = [{"name": "a", "vram_gb": 8.0, "vram_free_gb": 2.0},
               {"name": "b", "vram_gb": 24.0, "vram_free_gb": 20.0}]
        self.assertEqual(hw.budget({"ram_total_gb": 8, "ram_free_gb": 4,
                                    "gpus": two})["opencl_vram_gb"], 20.0)


class Wording(unittest.TestCase):
    def test_compact_count(self):
        self.assertEqual(hw.compact_count(130_000_000), "130M")
        self.assertEqual(hw.compact_count(8_000_000), "8M")
        self.assertEqual(hw.compact_count(1_500_000), "1.5M")
        self.assertEqual(hw.compact_count(50_000), "50k")
        self.assertEqual(hw.compact_count(2_900_000), "2.9M")
        self.assertEqual(hw.compact_count(800), "800")

    def test_summary_full(self):
        self.assertEqual(hw.summary(BIG), "\n".join([
            "[hardware]",
            "memory: 64 GB RAM, 40 GB free; 16 logical cores",
            "gpu: RTX 2080 Ti, 11 GB VRAM (9 GB free)",
            "one simulation may use about 20 GB",
            "pyro: draft up to 8M voxels, never above 130M",
            "particles (FLIP, POP): draft up to 4M, never above 50M",
            "[/hardware]"]))

    def test_summary_partial(self):
        text = hw.summary({"ram_total_gb": 16.0, "ram_free_gb": None,
                           "cores": None, "gpus": []})
        lines = text.splitlines()
        self.assertEqual(lines[1], "memory: 16 GB RAM")
        self.assertFalse(any(l.startswith("gpu:") for l in lines))
        self.assertNotIn("could not be read", text)

    def test_summary_unknown(self):
        text = hw.summary({"ram_total_gb": None, "ram_free_gb": None,
                           "cores": None, "gpus": []})
        lines = text.splitlines()
        self.assertFalse(any(l.startswith("memory:") for l in lines))
        self.assertIn("hardware could not be read: these are conservative "
                      "assumptions", lines)
        self.assertLessEqual(len(lines), 8)
        self.assertEqual((lines[0], lines[-1]), ("[hardware]", "[/hardware]"))

    def test_report(self):
        text = hw.report(BIG)
        self.assertIn("64 GB of RAM", text)
        self.assertIn("RTX 2080 Ti", text)
        self.assertIn("about 20 GB", text)
        self.assertIn("conservative", hw.report({"ram_total_gb": None,
                                                 "ram_free_gb": None}))


class Critical(unittest.TestCase):
    def test_thresholds(self):
        crit = lambda total, free: hw.memory_critical(  # noqa: E731
            {"ram_total_gb": total, "ram_free_gb": free})
        self.assertTrue(crit(16.0, 1.4))      # below 1.5 GB floor
        self.assertFalse(crit(16.0, 1.6))     # 6% of 16 = 0.96
        self.assertTrue(crit(64.0, 3.5))      # 6% of 64 = 3.84
        self.assertFalse(crit(64.0, 4.0))

    def test_unknown(self):
        self.assertFalse(hw.memory_critical({"ram_total_gb": 16.0,
                                             "ram_free_gb": None}))
        self.assertFalse(hw.memory_critical({}))


class Parsers(unittest.TestCase):
    def test_meminfo(self):
        text = ("MemTotal:       32768000 kB\nMemFree:         1000000 kB\n"
                "MemAvailable:   16384000 kB\nBuffers: 5 kB\n")
        total, free = hw.parse_meminfo(text)
        self.assertAlmostEqual(total, 31.25, places=2)
        self.assertAlmostEqual(free, 15.625, places=2)

    def test_meminfo_no_available(self):
        total, free = hw.parse_meminfo(
            "MemTotal: 1048576 kB\nMemFree: 524288 kB\nBuffers: 0 kB\n"
            "Cached: 262144 kB\n")
        self.assertAlmostEqual(total, 1.0)
        self.assertAlmostEqual(free, 0.75)

    def test_meminfo_garbage(self):
        self.assertEqual(hw.parse_meminfo("nonsense"), (None, None))

    def test_vm_stat(self):
        text = ("Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
                "Pages free:                               65536.\n"
                "Pages active:                            999999.\n"
                "Pages inactive:                           32768.\n"
                "Pages speculative:                        16384.\n"
                "Pages purgeable:                              0.\n")
        # (65536 + 32768 + 16384) pages * 16 KiB = 1.75 GiB
        self.assertAlmostEqual(hw.parse_vm_stat(text), 1.75)
        self.assertIsNone(hw.parse_vm_stat("nothing here"))

    def test_nvidia_smi(self):
        gpus = hw.parse_nvidia_smi(
            "NVIDIA GeForce RTX 2080 Ti, 11264, 9216\n"
            "NVIDIA RTX A4000, 16376, [N/A]\n\nbad line\n")
        self.assertEqual(len(gpus), 2)
        self.assertEqual(gpus[0], {"name": "NVIDIA GeForce RTX 2080 Ti",
                                   "vram_gb": 11.0, "vram_free_gb": 9.0})
        self.assertIsNone(gpus[1]["vram_free_gb"])
        self.assertEqual(hw.parse_nvidia_smi(""), [])


class Caching(unittest.TestCase):
    def setUp(self):
        hw._clear_cache()
        self.addCleanup(hw._clear_cache)
        self.ram_calls = 0
        self.free = 10.0

        def ram():
            self.ram_calls += 1
            return 32.0, self.free

        self.gpu_free = 5.0
        patches = [
            mock.patch.object(hw, "_read_ram", ram),
            mock.patch.object(hw, "_read_gpus", lambda: [
                {"name": "G", "vram_gb": 8.0, "vram_free_gb": self.gpu_free}]),
            mock.patch.object(hw, "_read_cores", lambda: 8),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_cached_then_fresh(self):
        a = hw.detect()
        self.assertEqual((a["ram_total_gb"], a["ram_free_gb"], a["cores"]),
                         (32.0, 10.0, 8))
        self.assertEqual(a["gpus"], [{"name": "G", "vram_gb": 8.0,
                                      "vram_free_gb": 5.0}])
        self.free = 3.0
        self.assertEqual(hw.detect()["ram_free_gb"], 10.0)       # cached
        self.assertEqual(self.ram_calls, 1)
        self.assertEqual(hw.detect(fresh=True)["ram_free_gb"], 3.0)
        self.assertEqual(self.ram_calls, 2)

    def test_expires_after_ttl(self):
        hw.detect()
        self.free = 2.0
        base = time.monotonic()
        with mock.patch.object(hw.time, "monotonic",
                               lambda: base + hw.FREE_TTL + 1):
            self.assertEqual(hw.detect()["ram_free_gb"], 2.0)

    def test_never_raises(self):
        with mock.patch.object(hw, "_read_ram", side_effect=RuntimeError):
            d = hw.detect(fresh=True)
        self.assertIsNone(d["ram_total_gb"])
        self.assertEqual(d["gpus"], [])


class WatchdogTests(unittest.TestCase):
    def _wait(self, cond, limit=3.0):
        end = time.monotonic() + limit
        while time.monotonic() < end and not cond():
            time.sleep(0.01)
        return cond()

    def test_trips_once_after_two(self):
        calls, probes = [], []

        def probe():
            probes.append(1)
            return True

        w = hw.Watchdog(lambda: calls.append(threading.current_thread().name),
                        interval=0.02, probe=probe)
        w.start()
        self.assertTrue(self._wait(lambda: w.tripped and calls))
        time.sleep(0.15)
        w.stop()
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(probes), 2)  # stopped watching after tripping
        self.assertNotEqual(calls[0], threading.current_thread().name)

    def test_one_reading_never_trips(self):
        seq = iter([True, False, True, False, True, False])
        calls = []
        w = hw.Watchdog(lambda: calls.append(1), interval=0.01,
                        probe=lambda: next(seq, False))
        w.start()
        time.sleep(0.2)
        w.stop()
        self.assertFalse(w.tripped)
        self.assertEqual(calls, [])

    def test_stop_is_prompt_and_idempotent(self):
        w = hw.Watchdog(lambda: None, interval=30.0, probe=lambda: False)
        w.stop()                      # before start
        w.start()
        t0 = time.monotonic()
        w.stop()
        w.stop()
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertFalse(w._thread.is_alive())

    def test_probe_exception_survived(self):
        state = {"n": 0}
        calls = []

        def probe():
            state["n"] += 1
            if state["n"] <= 2:
                raise RuntimeError("boom")
            return True

        w = hw.Watchdog(lambda: calls.append(1), interval=0.01, probe=probe)
        w.start()
        self.assertTrue(self._wait(lambda: w.tripped))
        w.stop()
        self.assertEqual(calls, [1])

    def test_callback_exception_survived(self):
        def bad():
            raise RuntimeError("boom")

        w = hw.Watchdog(bad, interval=0.01, probe=lambda: True)
        w.start()
        self.assertTrue(self._wait(lambda: w.tripped))
        w.stop()


class Interrupt(unittest.TestCase):
    def test_not_windows(self):
        with mock.patch.object(hw, "_is_windows", lambda: False), \
                mock.patch.object(hw, "_foreground_is_self",
                                  side_effect=AssertionError("must not look")):
            self.assertFalse(hw.interrupt_cook())

    def test_foreground_is_another_app(self):
        with mock.patch.object(hw, "_is_windows", lambda: True), \
                mock.patch.object(hw, "_foreground_is_self", lambda: False):
            self.assertFalse(hw.interrupt_cook())


class Smoke(unittest.TestCase):
    def test_real_detect(self):
        hw._clear_cache()
        d = hw.detect(fresh=True)
        self.assertGreater(d["ram_total_gb"], 1.0)
        self.assertGreaterEqual(d["cores"], 1)
        self.assertIsInstance(d["gpus"], list)
        self.assertTrue(d["os"])
        self.assertIn("[hardware]", hw.summary())
        self.assertIsInstance(hw.memory_critical(), bool)


if __name__ == "__main__":
    unittest.main()
