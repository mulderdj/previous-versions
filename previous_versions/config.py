"""Settings, password storage and starting restic."""
import json
import os
import subprocess
import tempfile
import threading

HOME = os.path.expanduser("~")
FIELDS = ("repository", "password_file", "backup_home", "host")
RESTIC_VARS = ("RESTIC_REPOSITORY", "RESTIC_REPOSITORY_FILE", "RESTIC_PASSWORD",
               "RESTIC_PASSWORD_FILE", "RESTIC_PASSWORD_COMMAND")
KEYRING_TIMEOUT = 60  # seconds; long enough to answer an unlock prompt


def config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or HOME + "/.config"
    return os.path.join(base, "previous-versions", "config.json")


def load():
    """The saved settings, or None if the app has not been set up."""
    try:
        with open(config_path(), encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    if not isinstance(data, dict) or not data.get("repository"):
        raise ValueError(f"No repository in {config_path()}")
    return {k: str(data.get(k) or "") for k in FIELDS}


def save(config):
    path = config_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))  # created with mode 600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({k: config[k] for k in FIELDS if config.get(k)}, f, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def validate(config):
    """A message describing what is wrong, or None."""
    repo = config["repository"]
    if not repo:
        return "Enter the location of your restic repository"
    if ":" not in repo and not repo.startswith(("/", "~/")):
        return "Use a full path for a local repository, such as /mnt/usb/backup"
    if config.get("backup_home") and not config["backup_home"].startswith("/"):
        return "The home folder in the backup must be a full path, such as /home/anna"
    if config.get("password_file") and not os.path.isfile(os.path.expanduser(config["password_file"])):
        return "The password file doesn’t exist"
    return None


# -- keyring

def _secret():
    import gi
    gi.require_version("Secret", "1")
    from gi.repository import Secret
    schema = Secret.Schema.new("io.github.previous_versions.Repository", Secret.SchemaFlags.NONE,
                               {"repository": Secret.SchemaAttributeType.STRING})
    return Secret, schema


def _keyring(call):
    """Run a keyring call that cannot hang when there is no working keyring."""
    from gi.repository import Gio
    cancel = Gio.Cancellable()
    timer = threading.Timer(KEYRING_TIMEOUT, cancel.cancel)
    timer.daemon = True
    timer.start()
    try:
        return call(cancel)
    except Exception as err:
        raise RuntimeError("Could not use the keyring. Unlock it and try again, or use a password file instead. "
                           f"({getattr(err, 'message', err)})") from None
    finally:
        timer.cancel()


def store_password(repository, password):
    secret, schema = _secret()
    if not _keyring(lambda cancel: secret.password_store_sync(
            schema, {"repository": repository}, secret.COLLECTION_DEFAULT,
            f"Previous Versions: {repository}", password, cancel)):
        raise RuntimeError("The keyring did not accept the password")


def lookup_password(repository):
    secret, schema = _secret()
    return _keyring(lambda cancel: secret.password_lookup_sync(schema, {"repository": repository}, cancel))


def get_password(config):
    """The password from the keyring, or None when a password file is used."""
    if config.get("password_file"):
        return None
    password = lookup_password(config["repository"])
    if not password:
        raise RuntimeError("The backup password isn’t in the keyring. Enter it again in the settings.")
    return password


# -- restic

def start_restic(config, password, args, **popen):
    """Start restic. The password never appears in arguments or the environment."""
    env = {k: v for k, v in os.environ.items() if k not in RESTIC_VARS}
    repo = config["repository"]
    env["RESTIC_REPOSITORY"] = os.path.expanduser(repo) if repo.startswith("~/") else repo
    if config.get("password_file"):
        cmd = ["restic", "--password-file", os.path.expanduser(config["password_file"]), *args]
        return subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, **popen)
    read, write = os.pipe()
    try:
        with os.fdopen(write, "wb") as f:
            f.write(password.encode())
        cmd = ["restic", "--password-file", f"/dev/fd/{read}", *args]
        return subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, pass_fds=(read,), **popen)
    finally:
        os.close(read)


def explain(code, stderr):
    if code == 10:
        return "There is no restic repository at that location"
    if code == 12:
        return "Wrong password"
    return stderr.strip()[-500:] or f"restic stopped with error {code}"


def test_connection(config, password, timeout=60):
    """List the snapshots, as restic describes them. Raises with a readable message."""
    try:
        proc = start_restic(config, password, ["snapshots", "--json", "--no-lock"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError:
        raise RuntimeError("restic is not installed") from None
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise RuntimeError("The repository did not respond in time") from None
    if proc.returncode:
        raise RuntimeError(explain(proc.returncode, err.decode(errors="replace")))
    return json.loads(out) or []


def suggest_home(snapshots, home=HOME):
    """The home folder used in the backup, if it is clearly a different one."""
    paths = {p for s in snapshots for p in s.get("paths", [])}
    inside = lambda p, root: p == root or p.startswith(root.rstrip("/") + "/")
    if any(inside(home, p) or inside(p, home) for p in paths):
        return ""
    homes = {"/".join(p.split("/")[:3]) for p in paths if p.startswith("/home/") and len(p) > 6}
    return homes.pop() if len(homes) == 1 else ""
