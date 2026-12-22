import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

tool = Path(__file__).resolve().with_name("heatguard")
loader = importlib.machinery.SourceFileLoader("heatguard", str(tool))
spec = importlib.util.spec_from_loader(loader.name, loader)
hg = importlib.util.module_from_spec(spec)
loader.exec_module(hg)


class Tests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.cache = patch.dict(os.environ, {"XDG_CACHE_HOME": scratch.name})
        self.cache.start()
        self.addCleanup(self.cache.stop)

    def sensor(self, index, name, label, value):
        hw = self.root / "hwmon" / ("hwmon" + str(index))
        hw.mkdir(parents=True)
        (hw / "name").write_text(name)
        (hw / "temp1_label").write_text(label)
        path = hw / "temp1_input"
        path.write_text(value)
        return path

    def test_choose_hottest_cpu_only(self):
        self.sensor(1, "k10temp", "Tctl", "59500")
        self.sensor(2, "coretemp", "Package id 0", "62000")
        self.sensor(3, "nvme", "Composite", "89000")
        self.sensor(4, "amdgpu", "edge", "93000")
        self.assertEqual(hg.hottest(hg.sensors(self.root)), ("coretemp/Package id 0", 62.0))

    def test_fallback_thermal_zone(self):
        zone = self.root / "thermal/thermal_zone0"
        zone.mkdir(parents=True)
        (zone / "type").write_text("acpitz")
        (zone / "temp").write_text("43000")
        self.assertEqual(hg.sensors(self.root), [])
        (zone / "type").write_text("x86_pkg_temp")
        self.assertEqual(hg.hottest(hg.sensors(self.root))[1], 43)

    def test_fail_closed(self):
        with self.assertRaises(RuntimeError):
            hg.hottest([])
        self.sensor(0, "k10temp", "Tdie", "42000")
        temp = self.sensor(1, "k10temp", "Tctl", "0")
        for value in ("0", "-100", "900000", "invalid", ""):
            temp.write_text(value)
            with self.assertRaises(RuntimeError):
                hg.hottest(hg.sensors(self.root))
        inputs = hg.sensors(self.root)
        temp.unlink()
        with self.assertRaises(RuntimeError):
            hg.hottest(inputs)

    def test_cooldown_resets_after_rebound(self):
        gate = hg.Gate(80, 70)
        values = [78, 80, 79, 70, 69, 71, 70, 69, 70, 75]
        self.assertEqual([gate.ready(v) for v in values],
                         [True, False, False, False, False, False, False, False, True, True])

    def test_cpuset(self):
        self.assertEqual(hg.assign({2, 5, 7, 9}, 1, 2, 2), {7, 9})
        self.assertEqual(hg.assign({3, 6, 8}, 1, 2, 2), {6, 8})
        self.assertEqual(hg.assign({6}, 0, 8, 2), {6})
        cpus = set(range(16))
        self.assertTrue(hg.assign(cpus, 0, 4, 2).isdisjoint(hg.assign(cpus, 1, 2, 2)))

    def test_private_slots(self):
        public = self.root / "public"
        public.mkdir()
        public.chmod(0o755)
        with self.assertRaises(RuntimeError):
            hg.reserve(public, 1)
        alias = self.root / "alias"
        alias.symlink_to(self.root)
        with self.assertRaises(RuntimeError):
            hg.reserve(alias, 1)
        (self.root / "slot-0").symlink_to(self.root / "other")
        with self.assertRaises(OSError):
            hg.reserve(self.root, 1)

    def test_no_launch_while_hot(self):
        with patch.object(hg, "hottest", return_value=("cpu", 86)), \
             patch.object(hg, "reserve") as reserve, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(hg.main(["run", "--timeout", "0", "--", "never"]), 75)
            reserve.assert_not_called()

    def test_status_json(self):
        out = io.StringIO()
        with patch.object(hg, "hottest", return_value=("cpu", 63.5)), contextlib.redirect_stdout(out):
            self.assertEqual(hg.main(["status", "--json"]), 0)
        self.assertEqual(json.loads(out.getvalue()), {
            "sensor": "cpu", "celsius": 63.5, "allowed_cpus": len(os.sched_getaffinity(0)),
        })

    def test_status_all(self):
        cpu = self.sensor(0, "k10temp", "Tctl", "59500")
        core = self.sensor(1, "coretemp", "Core 0", "62000")
        self.sensor(2, "nvme", "Composite", "89000")
        out = io.StringIO()
        with patch.object(hg, "sensors", return_value=hg.sensors(self.root)), \
             contextlib.redirect_stdout(out):
            self.assertEqual(hg.main(["status", "--all"]), 0)
            self.assertEqual(hg.main(["status", "--all", "--json"]), 0)
        first, second, data = out.getvalue().splitlines()
        self.assertEqual(first, f"k10temp/Tctl  59.5°C  ·  {cpu}")
        self.assertEqual(second, f"coretemp/Core 0  62.0°C  ·  {core}")
        self.assertEqual(json.loads(data), {"sensors": [
            {"sensor": "k10temp/Tctl", "celsius": 59.5, "path": str(cpu)},
            {"sensor": "coretemp/Core 0", "celsius": 62.0, "path": str(core)},
        ]})

    def test_status_all_shows_failed_sensor(self):
        self.sensor(0, "k10temp", "Tdie", "42000")
        bad = self.sensor(1, "k10temp", "Tctl", "0")
        out = io.StringIO()
        with patch.object(hg, "sensors", return_value=hg.sensors(self.root)), \
             patch.object(hg, "reserve") as reserve, contextlib.redirect_stdout(out):
            for args in (["status", "--all"], ["status", "--all", "--json"],
                         ["status"], ["run", "--timeout", "0", "--", "never"]):
                with self.assertRaises(RuntimeError):
                    hg.main(args)
            reserve.assert_not_called()
        good_line, bad_line, data = out.getvalue().splitlines()
        self.assertIn("42.0°C", good_line)
        self.assertEqual(bad_line, f"k10temp/Tctl  unavailable  ·  {bad}")
        self.assertEqual([row["celsius"] for row in json.loads(data)["sensors"]], [42.0, None])

    def test_status_all_without_sensors(self):
        out = io.StringIO()
        with patch.object(hg, "sensors", return_value=[]), contextlib.redirect_stdout(out):
            with self.assertRaises(RuntimeError):
                hg.main(["status", "--all", "--json"])
        self.assertEqual(json.loads(out.getvalue()), {"sensors": []})

    def test_timeout_while_cooling(self):
        with patch.object(hg, "hottest", return_value=("cpu", 86)), \
             patch.object(hg.time, "monotonic", side_effect=[10, 10, 11]), \
             patch.object(hg.time, "sleep") as sleep, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(hg.main(["run", "--timeout", "1", "--", "never"]), 75)
            sleep.assert_called_once_with(1)

    def test_invalid_settings(self):
        for options in (["--hot", "70"], ["--timeout", "nan"], ["--jobs", "0"], ["--cpus", "0"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                hg.main(["run", *options, "--", "never"])


# Use a synthetic reading for the subprocess. Never load the CPU to test throttling.
LAUNCH = """
import runpy, sys
main = runpy.run_path(sys.argv[1])['main']
main.__globals__['hottest'] = lambda inputs: ('test', 52.0)
sys.exit(main(sys.argv[2:]))
"""


class Foreground(unittest.TestCase):
    def test_nested_run_and_exec(self):
        with tempfile.TemporaryDirectory() as cache:
            env = dict(os.environ, XDG_CACHE_HOME=cache)
            base = [sys.executable, "-I", "-c", LAUNCH, str(tool), "run", "--jobs", "1", "--"]
            for command, code in [(base + ["true"], 75), (["sh", "-c", "kill -PIPE $$"], -signal.SIGPIPE),
                                  ([cache], 126), ([cache + "/missing"], 127)]:
                result = subprocess.run(base + command, env=env, capture_output=True, timeout=5)
                self.assertEqual(result.returncode, code, result.stderr)

    def test_nested_run_compares_directories_not_paths(self):
        with tempfile.TemporaryDirectory() as scratch:
            real, other, alias, moved = (Path(scratch) / name for name in ("real", "other", "alias", "moved"))
            real.mkdir()
            other.mkdir()
            alias.symlink_to(real)
            moved.symlink_to(real)
            # Keep the distinct cache busy so its nested runs reach the same-directory check.
            _, fd = hg.reserve(other / "heatguard-slots", 1)
            self.addCleanup(os.close, fd)
            # Both outcomes exit 75. A zero timeout keeps a missed alias from hanging, so check the message.
            base = [sys.executable, "-I", "-c", LAUNCH, str(tool), "run", "--jobs", "1", "--timeout", "0", "--"]
            repoint = ["sh", "-c", 'ln -sfn "$1" "$2" && shift 2 && exec "$@"', "sh", str(other), str(moved)]
            nested, waited = "Nested run would wait", "Wait limit reached"
            legacy = dict(os.environ, XDG_CACHE_HOME=str(other), HEATGUARD_ACTIVE=str(other / "heatguard-slots"))
            result = subprocess.run(base + ["true"], env=legacy, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 75, result.stderr)
            self.assertIn(nested, result.stderr)
            for label, outer, before, inner, expected in [
                    ("alias of parent cache", real, [], alias, nested),
                    ("parent used the alias", alias, [], real, nested),
                    ("distinct cache", real, [], other, waited),
                    ("alias repointed to a distinct cache", moved, repoint, moved, waited)]:
                with self.subTest(label):
                    command = base + before + ["env", f"XDG_CACHE_HOME={inner}"] + base + ["true"]
                    result = subprocess.run(command, env=dict(os.environ, XDG_CACHE_HOME=str(outer)),
                                            capture_output=True, text=True, timeout=5)
                    self.assertEqual(result.returncode, 75, result.stderr)
                    self.assertIn(expected, result.stderr)

    def test_two_workers_and_release(self):
        with tempfile.TemporaryDirectory() as cache:
            env = dict(os.environ, XDG_CACHE_HOME=cache)
            base = [sys.executable, "-I", "-c", LAUNCH, str(tool), "run", "--cpus", "1",
                    "--jobs", "1", "--timeout", "0", "--", sys.executable, "-I", "-c"]
            worker = ("import os,sys; print(len(os.sched_getaffinity(0)), os.nice(0),flush=True);"
                      "sys.stdin.readline()")
            allowed = os.sched_getaffinity(0)
            with subprocess.Popen(base+[worker], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, env=env) as first:
                try:
                    cpus, nice = map(int,first.stdout.readline().split())
                    self.assertEqual(cpus, 1)
                    self.assertGreaterEqual(nice, 10)
                    blocked = subprocess.run(base+["raise SystemExit(88)"], env=env,
                                             capture_output=True, timeout=5)
                    self.assertEqual(blocked.returncode, 75)
                finally:
                    first.communicate(input="done\n", timeout=5)
                self.assertEqual(first.returncode, 0)
            result = subprocess.run(base+["import sys; print(sys.argv[1]); sys.exit(17)", "$HOME with spaces"],
                                    env=env, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.stdout.strip(), "$HOME with spaces")
            self.assertEqual(result.returncode, 17)
            self.assertEqual(allowed, os.sched_getaffinity(0))


if __name__ == "__main__":
    unittest.main()
