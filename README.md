# Previous Versions

Step back through your [restic](https://restic.net) snapshots from GNOME Files: right-click a file or folder, move
through time, see what changed or was deleted, and restore a copy.

![The main window](docs/screenshot.png)

- Works with any restic repository: local, SFTP, S3, rclone and so on.
- Never overwrites a file. If it still exists, you get a dated copy beside it.
- Only reads your backup. It does **not** make backups; use restic, a timer or another tool for that.

## Install

You need restic, FUSE 3, `nautilus-python`, Python 3.11+ with PyGObject, GTK 4.12+ and libadwaita 1.6+.
Add rclone if your repository uses it.

On Fedora:

    sudo dnf install restic fuse3 nautilus-python python3-gobject gtk4 libadwaita

Then, without root:

    git clone https://github.com/mulderdj/previous-versions.git
    cd previous-versions
    ./install.sh
    nautilus -q

`./install.sh --uninstall` removes the app and keeps your settings.

## Set up

Open **Previous Versions** and choose **Set up**:

| Setting | Meaning |
|---|---|
| Restic repository | The same location you give restic, such as `/mnt/usb/backup`, `sftp:user@server:/backup` or `rclone:remote:folder` |
| Password | Kept in your keyring, not in the settings file |
| Password file | Use this instead if you already keep the password in a file |
| Home folder in the backup | Only if the backup was made under another home folder, such as `/home/anna` |
| Computer | Show snapshots from one computer when several share the repository |

Settings are saved in `~/.config/previous-versions/config.json`, and only after a successful connection.

Repositories that need extra variables, such as `AWS_ACCESS_KEY_ID` for S3, must have them set for the whole desktop
session, for example in `~/.config/environment.d/`. An rclone remote avoids that. SFTP needs a key that works without
a prompt.

## Good to know

- **Older** and **Newer** are also Alt+Left and Alt+Right.
- With **Skip snapshots without changes** on, they jump to versions where the selected item differs. For folders, only
  the direct contents are compared.
- Files are compared by size and modification time.
- "Not in this snapshot" means the folder did not exist yet or is excluded from the backup.

## Develop

    ./bin/previous-versions ~/Documents
    python3 -m unittest discover tests

## License

[MIT](LICENSE)
