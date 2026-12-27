"""The Previous Versions window."""
import mimetypes
import os
import signal
import stat
import sys
import threading
from datetime import datetime

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from . import config as settings  # noqa: E402
from .config import HOME  # noqa: E402
from .core import Snapshots, compare, human_size, preview_copy, restore  # noqa: E402
from .setup_dialog import SetupDialog  # noqa: E402


class Row(GObject.Object):
    def __init__(self, entry, state):
        super().__init__()
        self.entry, self.state = entry, state


class Window(Adw.ApplicationWindow):
    def __init__(self, app, target):
        super().__init__(application=app, title="Previous Versions", default_width=820, default_height=620)
        self.snaps, self.index, self.job, self.busy = Snapshots(), -1, 0, False
        self.opened = []  # every mount to close at exit
        self.select = None
        if os.path.isdir(target) and not os.path.islink(target):
            self.folder = target
        else:
            self.folder, self.select = os.path.split(target)
        self.build()
        self.connect_backup()

    # -- layout
    def button(self, icon, tip, action):
        b = Gtk.Button(icon_name=icon, tooltip_text=tip)
        b.connect("clicked", lambda *_: action())
        return b

    def build(self):
        self.title_widget = Adw.WindowTitle(title="Previous Versions")
        head = Adw.HeaderBar(title_widget=self.title_widget)
        self.up = self.button("go-up-symbolic", "Parent folder (Alt+Up)", self.go_up)
        head.pack_start(self.up)
        self.hidden = Gtk.ToggleButton(icon_name="view-reveal-symbolic", tooltip_text="Show hidden files",
                                       active=bool(self.select and self.select.startswith(".")))
        self.hidden.connect("toggled", lambda *_: self.load())
        head.pack_end(self.hidden)

        head.pack_end(self.button("emblem-system-symbolic", "Backup settings", self.settings))

        self.store = Gio.ListStore(item_type=Row)
        self.selection = Gtk.SingleSelection(model=self.store, autoselect=False, can_unselect=True)
        self.selection.connect("notify::selected-item", lambda *_: self.selected())
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self.row_setup)
        factory.connect("bind", self.row_bind)
        self.view = Gtk.ListView(model=self.selection, factory=factory)
        self.view.connect("activate", lambda _v, pos: self.activate_row(self.store[pos]))
        scroll = Gtk.ScrolledWindow(child=self.view, vexpand=True)

        self.status = Adw.StatusPage(vexpand=True)
        self.stack = Gtk.Stack()
        self.stack.add_named(scroll, "files")
        self.stack.add_named(self.status, "status")

        self.date = Gtk.Label(css_classes=["title-3"])
        self.count = Gtk.Label(css_classes=["dim-label"])
        self.older = Gtk.Button(label="‹ Older", tooltip_text="Alt+Left")
        self.newer = Gtk.Button(label="Newer ›", tooltip_text="Alt+Right")
        self.older.connect("clicked", lambda *_: self.step(-1))
        self.newer.connect("clicked", lambda *_: self.step(1))
        self.scale = Gtk.Scale(hexpand=True, draw_value=False)
        self.scale_handler = self.scale.connect("value-changed", self.scaled)
        line = Gtk.Box(spacing=12)
        for w in (self.older, self.scale, self.newer):
            line.append(w)
        self.skip = Gtk.CheckButton(label="Skip snapshots without changes", active=bool(self.select),
                                    tooltip_text="Compares the selected item, or this folder if nothing is selected",
                                    hexpand=True)
        self.open_btn = Gtk.Button(label="Open")
        self.open_btn.connect("clicked", lambda *_: self.activate_row(self.current()))
        self.restore_btn = Gtk.Button(label="Restore", css_classes=["suggested-action"],
                                      tooltip_text="Never overwrites: if the file still exists, a dated copy is placed beside it")
        self.restore_btn.connect("clicked", lambda *_: self.restore())
        actions = Gtk.Box(spacing=12)
        for w in (self.skip, self.open_btn, self.restore_btn):
            actions.append(w)
        bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12,
                         margin_start=12, margin_end=12)
        for w in (self.date, self.count, line, actions):
            bottom.append(w)

        bars = Adw.ToolbarView(content=self.stack, bottom_bar_style=Adw.ToolbarStyle.RAISED)
        bars.add_top_bar(head)
        bars.add_bottom_bar(bottom)
        self.toasts = Adw.ToastOverlay(child=bars)
        self.set_content(self.toasts)

        keys = Gtk.ShortcutController(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        for accel, fn in (("<Alt>Left", lambda: self.step(-1)), ("<Alt>Right", lambda: self.step(1)),
                          ("<Alt>Up", self.go_up), ("<Control>w", self.close)):
            keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string(accel),
                                               Gtk.CallbackAction.new(lambda _w, _a, f=fn: (f(), True)[1])))
        self.add_controller(keys)
        self.update_controls()

    def row_setup(self, _f, item):
        box = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        box.icon = Gtk.Image(pixel_size=24)
        box.name = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.MIDDLE)
        box.state = Gtk.Label()
        box.size = Gtk.Label(css_classes=["dim-label", "numeric"], xalign=1, width_chars=9)
        box.when = Gtk.Label(css_classes=["dim-label", "numeric"], xalign=1, width_chars=16)
        for w in (box.icon, box.name, box.state, box.size, box.when):
            box.append(w)
        item.set_child(box)

    def row_bind(self, _f, item):
        row, box = item.get_item(), item.get_child()
        e = row.entry
        if e.is_dir:
            box.icon.set_from_icon_name("folder")
        else:
            kind = mimetypes.guess_type(e.name)[0] or "application/octet-stream"
            box.icon.set_from_gicon(Gio.content_type_get_icon(kind))
        box.name.set_label(GLib.filename_display_name(e.name))
        box.state.set_label(row.state)
        box.state.set_css_classes(["error" if row.state.startswith("Deleted") else "accent"])
        box.size.set_label("" if e.is_dir else human_size(e.size))
        box.when.set_label(datetime.fromtimestamp(e.mtime).strftime("%Y-%m-%d %H:%M"))

    # -- background work; results of superseded jobs are dropped
    def run(self, work, done, failed=None, tracked=True):
        if tracked:
            self.job += 1
        job = self.job

        def finish(fn, value):
            if not tracked or job == self.job:
                fn(value)
            return False

        def body():
            try:
                result = work()
            except Exception as err:  # shown to the user
                GLib.idle_add(finish, failed or self.failed, err)
            else:
                GLib.idle_add(finish, done, result)
        threading.Thread(target=body, daemon=True).start()

    def failed(self, err):
        self.show_status("Could not read the backups", str(err), icon="dialog-error-symbolic", settings="Backup settings")
        self.update_controls()

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=6))

    def show_status(self, title, text="", icon=None, spinner=False, settings=None):
        self.status.set_title(title)
        self.status.set_description(GLib.markup_escape_text(text))
        self.status.set_icon_name(icon)
        child = None
        if spinner:
            child = Adw.Spinner(width_request=32, height_request=32, halign=Gtk.Align.CENTER)
        elif settings:
            child = Gtk.Button(label=settings, halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
            child.connect("clicked", lambda *_: self.settings())
        self.status.set_child(child)
        self.stack.set_visible_child_name("status")

    # -- connecting
    def connect_backup(self):
        """(Re)connect with the saved settings."""
        try:
            config = settings.load()
        except (OSError, ValueError) as err:
            self.failed(err)
            return
        old, self.snaps, self.index = self.snaps, Snapshots(config), -1
        threading.Thread(target=old.stop).start()
        self.store.remove_all()
        self.update_controls()
        if config is None:
            self.show_status("Connect your backup", "Browse and restore earlier versions of your files from a restic backup",
                             icon="document-open-recent-symbolic", settings="Set up")
            return
        self.show_status("Opening your backups…", "Reading the list of snapshots", spinner=True)

        def start(password):
            self.opened.append(self.snaps)
            try:
                self.snaps.start(password)
            except FileNotFoundError:
                self.failed("restic is not installed")
                return
            self.run(self.snaps.wait_ready, self.ready)
        self.run(lambda: settings.get_password(config), start)

    def settings(self):
        SetupDialog(self.connect_backup).present(self)

    # -- state
    def ready(self, _):
        n = len(self.snaps.items)
        if not n:
            self.show_status("No snapshots", "This backup has no snapshots for the chosen computer yet",
                             icon="document-open-recent-symbolic", settings="Backup settings")
            return
        self.scale.handler_block(self.scale_handler)
        self.scale.clear_marks()
        self.scale.set_adjustment(Gtk.Adjustment(lower=0, upper=max(n - 1, 1), step_increment=1, page_increment=1))
        if n <= 40:
            for i in range(n):
                self.scale.add_mark(i, Gtk.PositionType.BOTTOM, None)
        self.scale.handler_unblock(self.scale_handler)
        self.go(n - 1)

    def go(self, index):
        self.index = index
        self.scale.handler_block(self.scale_handler)
        self.scale.set_value(index)
        self.scale.handler_unblock(self.scale_handler)
        self.load()

    def scaled(self, scale):
        new = min(round(scale.get_value()), len(self.snaps.items) - 1)
        if new != self.index:
            self.index = new
            self.load()

    def step(self, delta):
        if self.index < 0:
            return
        index, folder, skip = self.index, self.folder, self.skip.get_active()

        def done(new):
            if new is not None:
                self.go(new)
            else:
                way = "older" if delta < 0 else "newer"
                self.toast(f"No {way} version that differs" if skip else f"No {way} snapshots")
        self.run(lambda: self.snaps.step(index, delta, folder, self.select, skip), done)

    def load(self):
        if self.index < 0:
            return
        index, folder, hidden = self.index, self.folder, self.hidden.get_active()

        def work():
            items = self.snaps.listing(index, folder)
            if items is None:
                return None
            return [Row(e, compare(e, folder)) for e in items if hidden or not e.name.startswith(".")]
        self.run(work, self.loaded)
        self.update_controls()

    def loaded(self, rows):
        want = self.select
        self.busy = True
        self.store.splice(0, len(self.store), rows or [])
        pos = next((i for i, r in enumerate(rows or []) if r.entry.name == want), Gtk.INVALID_LIST_POSITION)
        self.selection.set_selected(pos)
        self.busy = False
        if rows is None:
            self.show_status("Not in this snapshot", "This folder didn’t exist yet, or it’s excluded from the backup",
                             icon="folder-symbolic")
        elif not rows:
            self.show_status("Empty folder", "", icon="folder-symbolic")
        else:
            self.stack.set_visible_child_name("files")
            if pos != Gtk.INVALID_LIST_POSITION:
                self.view.scroll_to(pos, Gtk.ListScrollFlags.NONE, None)
        self.update_controls()

    def selected(self):
        if self.busy:
            return  # keep following the same name while moving between snapshots
        row = self.current()
        self.select = row.entry.name if row else None
        self.update_controls()

    def current(self):
        return self.selection.get_selected_item()

    def update_controls(self):
        n, i, row = len(self.snaps.items), self.index, self.current()
        self.older.set_sensitive(i > 0)
        self.newer.set_sensitive(0 <= i < n - 1)
        self.scale.set_sensitive(n > 1)
        self.up.set_sensitive(self.folder != "/")
        self.open_btn.set_sensitive(row is not None)
        self.restore_btn.set_sensitive(row is not None)
        home = self.folder == HOME or self.folder.startswith(HOME + "/")
        self.title_widget.set_subtitle(GLib.filename_display_name("~" + self.folder[len(HOME):] if home else self.folder))
        if i >= 0:
            self.date.set_label(self.snaps.items[i][0].strftime("%A %-d %B %Y, %H:%M"))
            self.count.set_label(f"Snapshot {i + 1} of {n}")

    def go_up(self):
        if self.folder != "/" and self.index >= 0:
            self.folder, self.select = os.path.split(self.folder)
            self.load()

    # -- actions
    def activate_row(self, row):
        if row is None:
            return
        e = row.entry
        if e.is_dir:
            self.folder, self.select = os.path.join(self.folder, e.name), None
            self.load()
            return
        if not stat.S_ISREG(e.mode):
            self.toast("Only regular files can be opened")
            return
        source, when = self.snaps.path(self.index, os.path.join(self.folder, e.name)), self.snaps.items[self.index][0]
        self.toast("Opening a read-only copy…")

        def done(path):
            launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(path))

            def launched(source_, result):
                try:
                    source_.launch_finish(result)
                except GLib.Error as err:
                    self.toast(f"Could not open: {err.message}")
            launcher.launch(self, None, launched)
        self.run(lambda: preview_copy(source, e.name, when), done,
                 lambda err: self.toast(f"Could not open: {err}"), tracked=False)

    def restore(self):
        row = self.current()
        if row is None:
            return
        name, folder, when = row.entry.name, self.folder, self.snaps.items[self.index][0]
        source = self.snaps.path(self.index, os.path.join(folder, name))
        self.toast(f"Restoring {name}…")

        def done(path):
            self.toast(f"Restored as {os.path.basename(path)}")
            self.load()
        self.run(lambda: restore(source, folder, name, when), done,
                 lambda err: self.toast(f"Restore failed: {err}"), tracked=False)


def main():
    target = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else HOME
    app = Adw.Application(application_id="io.github.previous_versions", flags=Gio.ApplicationFlags.NON_UNIQUE)
    windows = []

    def activate(_app):
        windows.append(Window(app, target))
        windows[0].present()
    app.connect("activate", activate)
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, lambda: (app.quit(), False)[1])
    try:
        return app.run(None)
    finally:
        for window in windows:
            for snaps in window.opened:
                snaps.stop()
