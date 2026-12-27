#!/usr/bin/bash
# Install for the current user, without root. Run with --uninstall to remove it.
set -euo pipefail
here=$(dirname "$(realpath "$0")")
prefix="$HOME/.local"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
bin="$prefix/bin/previous-versions"
lib="$prefix/share/previous-versions"
desktop="$data/applications/previous-versions.desktop"
extension="$data/nautilus-python/extensions/previous-versions.py"

if [ "${1:-}" = "--uninstall" ]; then
    rm -f "$bin" "$desktop" "$extension" "$lib"/previous_versions/*.py
    [ ! -d "$lib" ] || find "$lib" -depth -type d -empty -delete
    echo "Removed. Your backups were not touched."
    echo "Settings are still in ${XDG_CONFIG_HOME:-$HOME/.config}/previous-versions"
    exit 0
fi

missing=()
command -v restic >/dev/null || missing+=("restic")
command -v fusermount3 >/dev/null || missing+=("fuse3")
/usr/bin/python3 -I - <<'P' 2>/dev/null || missing+=("Python 3.11+ with PyGObject, GTK 4.12+ and libadwaita 1.6+")
import sys
assert sys.version_info >= (3, 11)
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk
assert (Gtk.get_major_version(), Gtk.get_minor_version()) >= (4, 12)
assert (Adw.get_major_version(), Adw.get_minor_version()) >= (1, 6)
P
compgen -G "/usr/lib*/nautilus/extensions-4/libnautilus-python.so" >/dev/null ||
    compgen -G "/usr/lib/*/nautilus/extensions-4/libnautilus-python.so" >/dev/null ||
    missing+=("nautilus-python (python3-nautilus on Debian and Ubuntu)")
if [ ${#missing[@]} -gt 0 ]; then
    echo "Install these first:" >&2
    printf '  - %s\n' "${missing[@]}" >&2
    exit 1
fi

install -Dm755 "$here/bin/previous-versions" "$bin"
install -Dm644 -t "$lib/previous_versions" "$here"/previous_versions/*.py
install -Dm644 "$here/data/nautilus-extension.py" "$extension"
mkdir -p "$(dirname "$desktop")"
text=$(<"$here/data/previous-versions.desktop.in")
printf '%s\n' "${text//@BIN@/"$bin"}" > "$desktop"
echo "Installed. Open Previous Versions from your app menu, or right-click in GNOME Files."
echo "To load the right-click item, close your Files windows and run: nautilus -q"
