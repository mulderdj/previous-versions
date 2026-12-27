"""Reading snapshots through a private, read-only `restic mount`, and restoring from them."""
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import time
from datetime import datetime

from .config import HOME, explain, start_restic

CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or HOME + "/.cache", "previous-versions")
STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(Z|[+-]\d\d:\d\d)")


class Entry:
    def __init__(self, name, st):
        self.name, self.mode = name, st.st_mode
        self.size, self.mtime = st.st_size, int(st.st_mtime)
        self.is_dir = stat.S_ISDIR(st.st_mode)

    @property
    def signature(self):
        return (self.name, stat.S_IFMT(self.mode), None if self.is_dir else self.size, self.mtime)


def lstat_entry(path):
    try:
        return Entry(os.path.basename(path), os.lstat(path))
    except (FileNotFoundError, NotADirectoryError):
        return None


class Snapshots:
    """The mounted repository. `start` must be called from the main thread."""

    def __init__(self, config=None):
        self.config = config or {}
        self.dir = self.proc = self.log = None
        self.items = []  # (datetime, root), oldest first

    def start(self, password):
        self.dir = tempfile.mkdtemp(prefix="previous-versions-", dir=os.environ.get("XDG_RUNTIME_DIR"))
        self.log = tempfile.TemporaryFile()
        args = ["mount", "--no-lock"]
        if self.config.get("host"):
            args += ["--host", self.config["host"]]
        self.proc = start_restic(self.config, password, args + [self.dir], stdout=self.log, stderr=self.log)

    def wait_ready(self, timeout=90):
        base, end = self.dir + "/snapshots", time.monotonic() + timeout
        while not os.path.ismount(self.dir):
            if self.proc.poll() is not None or time.monotonic() > end:
                self.log.seek(0)
                text = self.log.read().decode(errors="replace")
                raise RuntimeError(explain(self.proc.returncode, text) if self.proc.returncode
                                   else "The repository did not respond in time")
            time.sleep(0.1)
        found = []
        for name in os.listdir(base):
            when = STAMP.match(name)  # skips "latest"; same-second snapshots end in -1, -2, ...
            if when:
                found.append((datetime.fromisoformat(when[0]).astimezone(), os.path.join(base, name)))
        self.items = sorted(found)

    def path(self, index, path):
        """Where a local path is found in a snapshot."""
        old = self.config.get("backup_home", "").rstrip("/")
        if old and (path == HOME or path.startswith(HOME + "/")):
            path = old + path[len(HOME):]
        return self.items[index][1] + path

    def listing(self, index, folder):
        """Entries of a folder, or None if it is not in this snapshot."""
        try:
            with os.scandir(self.path(index, folder)) as it:
                out = [Entry(e.name, e.stat(follow_symlinks=False)) for e in it]
        except (FileNotFoundError, NotADirectoryError):
            return None
        return sorted(out, key=lambda e: (not e.is_dir, e.name.casefold()))

    def signature(self, index, folder, name=None):
        if name:
            entry = lstat_entry(self.path(index, os.path.join(folder, name)))
            return entry and entry.signature
        items = self.listing(index, folder)
        return None if items is None else [e.signature for e in items]

    def step(self, index, delta, folder, name=None, skip_same=False):
        """The next index in a direction, or None. Can skip snapshots without changes."""
        new = index + delta
        if skip_same:
            here = self.signature(index, folder, name)
            while 0 <= new < len(self.items) and self.signature(new, folder, name) == here:
                new += delta
        return new if 0 <= new < len(self.items) else None

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGINT)
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                subprocess.run(["fusermount3", "-uz", self.dir], check=False)
                self.proc.kill()
        if self.log:
            self.log.close()
        if self.dir and not os.path.ismount(self.dir):
            try:
                os.rmdir(self.dir)  # only ever removes an empty folder
            except OSError:
                pass


def compare(entry, folder):
    """How a backed-up entry relates to what is on disk now."""
    now = lstat_entry(os.path.join(folder, entry.name))
    if now is None:
        return "Deleted since"
    if stat.S_IFMT(now.mode) != stat.S_IFMT(entry.mode):
        return "Changed since"
    if entry.is_dir:
        return ""
    return "" if (now.size, now.mtime) == (entry.size, entry.mtime) else "Changed since"


def restore_target(folder, name, when):
    """The original name if it is free, otherwise a dated name beside it."""
    first = os.path.join(folder, name)
    if not os.path.lexists(first):
        return first
    stem, ext = os.path.splitext(name)
    label = when.strftime("%Y-%m-%d %H.%M")
    n = 1
    while True:
        extra = "" if n == 1 else f" {n}"
        path = os.path.join(folder, f"{stem} ({label}){extra}{ext}")
        if not os.path.lexists(path):
            return path
        n += 1


def restore(source, folder, name, when):
    os.makedirs(folder, exist_ok=True)
    target = restore_target(folder, name, when)
    # Build beside the target, so an interrupted restore never looks complete.
    work = tempfile.mkdtemp(prefix=".previous-versions-", dir=folder)
    try:
        part = os.path.join(work, "item")
        if os.path.isdir(source) and not os.path.islink(source):
            shutil.copytree(source, part, symlinks=True)
        else:
            shutil.copy2(source, part, follow_symlinks=False)
        if os.path.lexists(target):
            target = restore_target(folder, name, when)
        os.rename(part, target)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return target


def preview_copy(source, name, when):
    os.makedirs(CACHE, mode=0o700, exist_ok=True)
    for old in os.scandir(CACHE):
        if old.is_dir(follow_symlinks=False) and old.stat().st_mtime < time.time() - 86400:
            shutil.rmtree(old.path, ignore_errors=True)
    stem, ext = os.path.splitext(name)
    target = os.path.join(tempfile.mkdtemp(dir=CACHE), f"{stem} ({when:%Y-%m-%d %H.%M}){ext}")
    shutil.copyfile(source, target)
    os.chmod(target, 0o400)
    return target


def human_size(n):
    for unit in ("B", "kB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
