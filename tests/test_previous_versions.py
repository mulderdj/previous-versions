"""Run with: python3 -m unittest discover tests   (needs restic and FUSE)"""
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="previous-versions-test-")
# Set before importing: the app reads these once.
os.environ.update(HOME=TMP + "/home/anna2", XDG_CONFIG_HOME=TMP + "/config", XDG_CACHE_HOME=TMP + "/cache",
                  RESTIC_PASSWORD="must-be-ignored", RESTIC_REPOSITORY="/must/be/ignored")
sys.path.insert(0, ROOT)
from previous_versions import config, core  # noqa: E402

HOME, REPO, DOCS = config.HOME, TMP + "/repo", config.HOME + "/docs"


def restic(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("RESTIC_")}
    subprocess.run(["restic", "-q", "-r", REPO, *args], env=dict(env, RESTIC_PASSWORD="secret"), check=True)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def read(path):
    with open(path) as f:
        return f.read()


def setUpModule():
    restic("init")

    def backup(day, host="laptop", path=DOCS):
        restic("backup", path, "--host", host, "--time", f"2026-01-{day:02} 10:00:00")
    write(DOCS + "/report.txt", "v1")
    write(DOCS + "/same.txt", "same")
    write(DOCS + "/sub/inner.txt", "inner")
    write(DOCS + "/we ird [1]&.txt", "odd")
    os.symlink("same.txt", DOCS + "/link")
    backup(1)
    backup(2)
    write(DOCS + "/report.txt", "version2")
    write(DOCS + "/deleted.txt", "gone")
    backup(3)
    write(DOCS + "/report.txt", "third version")
    os.unlink(DOCS + "/deleted.txt")
    backup(4)
    write(TMP + "/other/x", "x")
    backup(4, "server", TMP + "/other")  # same second, other computer


def tearDownModule():
    shutil.rmtree(TMP)


class Mounted(unittest.TestCase):
    settings = {"repository": REPO, "host": "laptop"}

    def setUp(self):
        self.snaps = core.Snapshots(self.settings)
        self.addCleanup(self.snaps.stop)
        self.snaps.start("secret")
        self.snaps.wait_ready()


class Browsing(Mounted):
    def test_only_the_chosen_computer(self):
        self.assertEqual(len(self.snaps.items), 4)

    def test_step(self):
        step = self.snaps.step
        self.assertEqual(step(3, -1, DOCS), 2)
        self.assertIsNone(step(3, 1, DOCS))
        self.assertEqual(step(3, -1, DOCS, "report.txt", True), 2)
        self.assertEqual(step(2, -1, DOCS, "report.txt", True), 1)
        self.assertIsNone(step(1, -1, DOCS, "report.txt", True))

    def test_compare(self):
        states = {e.name: core.compare(e, DOCS) for e in self.snaps.listing(2, DOCS)}
        self.assertEqual(states["deleted.txt"], "Deleted since")
        self.assertEqual(states["report.txt"], "Changed since")
        self.assertEqual(states["same.txt"], "")
        self.assertIsNone(self.snaps.listing(0, DOCS + "/nope"))

    def test_stop_cleans_up(self):
        self.snaps.stop()
        self.assertFalse(os.path.exists(self.snaps.dir))


class AllComputers(Mounted):
    settings = {"repository": REPO}

    def test_same_second_snapshots_are_kept(self):
        self.assertEqual(len(self.snaps.items), 5)


class OtherHome(Mounted):
    settings = {"repository": REPO, "host": "laptop", "backup_home": TMP + "/home/anna2/docs"}

    def test_home_is_mapped(self):
        self.assertIn("report.txt", [e.name for e in self.snaps.listing(0, HOME)])


class Restoring(Mounted):
    def restore(self, name, folder, index=0):
        return core.restore(self.snaps.path(index, f"{DOCS}/{name}"), folder, name, self.snaps.items[index][0])

    def test_never_overwrites(self):
        out = TMP + "/out1"
        write(out + "/report.txt", "current")
        first, second = self.restore("report.txt", out), self.restore("report.txt", out)
        self.assertEqual(os.path.basename(first), "report (2026-01-01 10.00).txt")
        self.assertNotEqual(first, second)
        self.assertEqual((read(first), read(out + "/report.txt")), ("v1", "current"))
        self.assertEqual(len(os.listdir(out)), 3)

    def test_kinds(self):
        out = TMP + "/out2/new"
        self.assertEqual(self.restore("deleted.txt", out, 2), out + "/deleted.txt")
        self.assertEqual(read(self.restore("we ird [1]&.txt", out)), "odd")
        self.assertEqual(read(self.restore("sub", out) + "/inner.txt"), "inner")
        self.assertTrue(os.path.islink(self.restore("link", out)))

    def test_failure_leaves_nothing(self):
        out = TMP + "/out3"
        with self.assertRaises(FileNotFoundError):
            self.restore("missing", out)
        self.assertEqual(os.listdir(out), [])

    def test_preview_is_read_only(self):
        path = core.preview_copy(self.snaps.path(0, DOCS + "/report.txt"), "report.txt", self.snaps.items[0][0])
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o400)


class Settings(unittest.TestCase):
    def test_round_trip(self):
        self.assertIsNone(config.load())
        config.save({"repository": REPO, "password_file": "", "backup_home": "", "host": "laptop"})
        self.assertEqual(config.load()["host"], "laptop")
        self.assertEqual(stat.S_IMODE(os.stat(config.config_path()).st_mode), 0o600)
        self.assertNotIn("password", read(config.config_path()))
        os.unlink(config.config_path())

    def test_validate(self):
        ok = {"repository": "rclone:remote:x", "password_file": "", "backup_home": ""}
        self.assertIsNone(config.validate(ok))
        for bad in ({"repository": ""}, {"repository": "relative"}, {"backup_home": "anna"}, {"password_file": "/nope"}):
            self.assertTrue(config.validate(ok | bad))

    def test_connection(self):
        self.assertEqual(len(config.test_connection({"repository": REPO}, "secret")), 5)
        write(TMP + "/pw", "secret\n")
        self.assertEqual(len(config.test_connection({"repository": REPO, "password_file": TMP + "/pw"}, None)), 5)
        with self.assertRaisesRegex(RuntimeError, "Wrong password"):
            config.test_connection({"repository": REPO}, "wrong")
        with self.assertRaisesRegex(RuntimeError, "no restic repository"):
            config.test_connection({"repository": TMP + "/none"}, "secret")

    def test_suggest_home(self):
        snap = lambda *p: [{"paths": list(p)}]
        self.assertEqual(config.suggest_home(snap("/home/anna"), "/home/bob"), "/home/anna")
        self.assertEqual(config.suggest_home(snap("/home/bob/docs"), "/home/bob"), "")
        self.assertEqual(config.suggest_home(snap("/"), "/home/bob"), "")
        self.assertEqual(config.suggest_home(snap("/home/a", "/home/c"), "/home/bob"), "")


if __name__ == "__main__":
    unittest.main()
