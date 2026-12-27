"""The dialog that connects the app to a restic repository."""
import platform
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import config as settings  # noqa: E402

ALL = "All computers"


class SetupDialog(Adw.Dialog):
    def __init__(self, on_saved):
        super().__init__(title="Backup Settings", content_width=520, content_height=600)
        self.on_saved = on_saved
        try:
            self.old = settings.load() or {}
        except (OSError, ValueError):
            self.old = {}

        self.repo = Adw.EntryRow(title="Restic repository", text=self.old.get("repository", ""))
        self.password = Adw.PasswordEntryRow(title="Password")
        self.file = Adw.EntryRow(title="Password file, instead of a password", text=self.old.get("password_file", ""))
        where = Adw.PreferencesGroup(
            title="Backup", description="For example /mnt/usb/backup, sftp:user@server:/backup or rclone:remote:folder. "
                                        "The password is kept in your keyring.")
        for row in (self.repo, self.password, self.file):
            where.add(row)
        if self.old and not self.old.get("password_file"):
            self.password.set_title("Password (leave empty to keep the current one)")

        self.home = Adw.EntryRow(title="Home folder in the backup, if different", text=self.old.get("backup_home", ""))
        self.host = Adw.ComboRow(title="Computer", subtitle="Show only snapshots made on this computer")
        self.set_hosts([self.old["host"]] if self.old.get("host") else [], self.old.get("host"))
        options = Adw.PreferencesGroup(title="Options", description=f"Your home folder on this computer is {settings.HOME}")
        options.add(self.home)
        options.add(self.host)

        self.test_btn = Gtk.Button(label="Test connection", halign=Gtk.Align.CENTER, css_classes=["pill"])
        self.test_btn.connect("clicked", lambda *_: self.check(save=False))
        self.result = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, selectable=True)
        testing = Adw.PreferencesGroup()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.append(self.test_btn)
        box.append(self.result)
        testing.add(box)

        page = Adw.PreferencesPage()
        for group in (where, options, testing):
            page.add(group)
        self.save_btn = Gtk.Button(label="Save", css_classes=["suggested-action"])
        self.save_btn.connect("clicked", lambda *_: self.check(save=True))
        head = Adw.HeaderBar()
        head.pack_start(self.save_btn)
        view = Adw.ToolbarView(content=page)
        view.add_top_bar(head)
        self.set_child(view)

    def set_hosts(self, hosts, chosen):
        self.hosts = [""] + sorted(hosts)
        self.host.set_model(Gtk.StringList.new([ALL] + self.hosts[1:]))
        self.host.set_selected(self.hosts.index(chosen) if chosen in self.hosts else 0)

    def values(self):
        return {"repository": self.repo.get_text().strip(), "password_file": self.file.get_text().strip(),
                "backup_home": self.home.get_text().strip().rstrip("/"), "host": self.hosts[self.host.get_selected()]}

    def say(self, text, css=None):
        self.result.set_label(text)
        self.result.set_css_classes([css] if css else [])

    def check(self, save):
        """Try the settings. They are only saved if they work."""
        config, typed = self.values(), self.password.get_text()
        problem = settings.validate(config)
        if problem:
            self.say(problem, "error")
            return
        self.say("Connecting…")
        for button in (self.test_btn, self.save_btn):
            button.set_sensitive(False)

        def work():
            try:
                password = None if config["password_file"] else typed or settings.get_password(config)
                snapshots = settings.test_connection(config, password)
                if save:
                    if password and typed:
                        settings.store_password(config["repository"], password)
                    settings.save(config)
            except Exception as err:  # shown in the dialog
                GLib.idle_add(self.finished, None, str(getattr(err, "message", err)), save)
            else:
                GLib.idle_add(self.finished, snapshots, None, save)
        threading.Thread(target=work, daemon=True).start()

    def finished(self, snapshots, error, saved):
        for button in (self.test_btn, self.save_btn):
            button.set_sensitive(True)
        if error:
            self.say(error, "error")
        elif saved:
            self.close()
            self.on_saved()
        else:
            hosts = {s.get("hostname", "") for s in snapshots} - {""}
            chosen = self.hosts[self.host.get_selected()]
            if not chosen and len(hosts) > 1 and platform.node() in hosts:
                chosen = platform.node()
            self.set_hosts(hosts | ({chosen} - {""}), chosen)
            text = f"Connected. Found {len(snapshots)} snapshot{'' if len(snapshots) == 1 else 's'}."
            home = settings.suggest_home(snapshots)
            if home and not self.home.get_text().strip():
                self.home.set_text(home)
                text += f" They were made under {home}, so I filled that in above."
            self.say(text, "success")
        return False
