"""Adds "Previous Versions" to the right-click menu in GNOME Files (needs nautilus-python)."""
import os
import subprocess

from gi.repository import GObject, Nautilus

APP = os.path.expanduser("~/.local/bin/previous-versions")


class PreviousVersionsExtension(GObject.GObject, Nautilus.MenuProvider):
    def _items(self, name, file):
        path = file.get_location().get_path()  # None for places that are not on this computer
        if not path or not os.path.exists(APP):
            return []
        item = Nautilus.MenuItem(name=f"PreviousVersions::{name}", label="Previous Versions",
                                 tip="Browse and restore earlier versions from your backup")
        item.connect("activate", lambda _item: subprocess.Popen([APP, path], start_new_session=True))
        return [item]

    def get_file_items(self, files):
        return self._items("file", files[0]) if len(files) == 1 else []

    def get_background_items(self, folder):
        return self._items("folder", folder)
