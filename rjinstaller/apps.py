"""Install, update, remove and control applications."""
import datetime
import os
import secrets
import shutil
import socket
import sqlite3
import time
import urllib.request
from pathlib import Path

from . import github
from .common import (BACKUP_DIR, BIN, ENTRY, ETC, INSTALL_DIR, LOG, OPT, SYSTEMD, TEST_MODE, VAR,
                     RJError, ask, ask_yes_no, bold, info, load_conf, load_state, ok, read_env,
                     run, save_state, sudo_prefix, valid_name, warn, write_env)

import sys

STD_QUESTIONS = [
    ("PORT", "Port the app should listen on", None),
    ("HOST", "Bind address (127.0.0.1 = this PC only, 0.0.0.0 = whole network)", "127.0.0.1"),
    ("LOG_LEVEL", "Log level (DEBUG/INFO/WARNING/ERROR)", "INFO"),
]


class Paths:
    def __init__(self, name):
        self.name = name
        self.opt = OPT / name
        self.code = self.opt / "app"
        self.venv = self.opt / "venv"
        self.env = ETC / name / f"{name}.env"
        self.etc = ETC / name
        self.data = VAR / name
        self.log = LOG / name
        self.wrapper = BIN / name
        self.unit = SYSTEMD / f"{name}.service"


def now():
    return datetime.datetime.now().isoformat(timespec="seconds")


# ---------- system helpers ----------
def systemctl(*args, check=True):
    if TEST_MODE:
        return None
    return run([*sudo_prefix(), "systemctl", *args], check=check, capture=True)


def is_active(name) -> bool:
    if TEST_MODE:
        return False
    return run(["systemctl", "is-active", "--quiet", name], check=False).returncode == 0


def is_enabled(name) -> bool:
    if TEST_MODE:
        return False
    return run(["systemctl", "is-enabled", "--quiet", name], check=False).returncode == 0


def port_free(port: int, host="0.0.0.0") -> bool:
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def check_prereqs():
    missing = [c for c in ("git", "python3") if not shutil.which(c)]
    if not TEST_MODE and not shutil.which("systemctl"):
        missing.append("systemctl (systemd)")
    if missing:
        raise RJError("Missing required tools: " + ", ".join(missing))
    r = run([sys.executable, "-c", "import venv, ensurepip"], check=False, capture=True)
    if r.returncode != 0:
        raise RJError("Python venv support is missing. On Debian/Ubuntu: sudo apt install python3-venv")


def ensure_user(name):
    if TEST_MODE:
        return
    if run(["id", "-u", name], check=False, capture=True).returncode != 0:
        run(["useradd", "--system", "--no-create-home", "--shell", "/usr/sbin/nologin", name])


def chown(path, user, group, recursive=False):
    if TEST_MODE:
        return
    run(["chown", *(["-R"] if recursive else []), f"{user}:{group}", path])


# ---------- manifest / config ----------
def pip_install(p: Paths, manifest):
    req = p.code / manifest["requirements"]
    if req.exists() and req.read_text().strip():
        info("Installing Python dependencies")
        run([p.venv / "bin" / "python", "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", req])


def run_hook(p: Paths, manifest, hook):
    script = manifest["hooks"].get(hook)
    if not script:
        return
    path = (p.code / script).resolve()
    if p.code.resolve() not in path.parents or not path.exists():
        raise RJError(f"Hook '{hook}' script not found: {script}")
    info(f"Running {hook} hook")
    env = dict(os.environ)
    env.update(read_env(p.env))
    env["APP_DIR"] = str(p.code)
    run(["bash", path], cwd=p.code, env=env)


def gather_config(manifest, p: Paths, repo_url, branch, assume_yes, overrides, state):
    cfg = {}
    used_ports = {str(a.get("port")) for a in state.values()}
    print()
    print(bold(f"Configure {manifest['name']}"))
    for key, prompt, default in STD_QUESTIONS:
        if default is None:
            default = str(manifest["default_port"])
            while default in used_ports or not port_free(int(default)):
                default = str(int(default) + 1)
        val = overrides.get(key)
        if val is None:
            val = ask(prompt, default, assume_yes=assume_yes)
        if key == "PORT":
            while True:
                if not val.isdigit() or not 1 <= int(val) <= 65535:
                    warn("Port must be a number between 1 and 65535")
                elif val in used_ports:
                    warn(f"Port {val} is already used by another installed app")
                elif not port_free(int(val)):
                    warn(f"Port {val} is already in use on this PC")
                else:
                    break
                if assume_yes or not sys.stdin.isatty():
                    raise RJError(f"Port {val} is not usable")
                val = ask(prompt, default)
        cfg[key] = val
    for item in manifest["config"]:
        key = item.get("key", "")
        if not key.replace("_", "").isalnum() or not key.isupper():
            raise RJError(f"Invalid config key in manifest: {key!r}")
        secret = bool(item.get("secret"))
        default = str(item.get("default", ""))
        val = overrides.get(key)
        if val is None:
            val = ask(item.get("prompt", key), default, secret=secret, assume_yes=assume_yes)
        if secret and not val:
            val = secrets.token_urlsafe(16)
            info(f"Generated {key}: {val}  (stored in {p.env})")
        cfg[key] = val
    return {
        **cfg,
        "APP_NAME": manifest["name"],
        "DATA_DIR": str(p.data),
        "LOG_DIR": str(p.log),
        "DB_PATH": str(p.data / f"{manifest['name']}.db"),
        "SECRET_KEY": secrets.token_hex(32),
        "REPO_URL": repo_url,
        "REPO_BRANCH": branch,
    }


UNIT = """[Unit]
Description={desc}
After=network.target

[Service]
Type=simple
User={name}
Group={name}
WorkingDirectory={code}
EnvironmentFile={env}
Environment=PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ExecStart={venv}/bin/python {code}/{entry}
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
ProtectSystem=full
ProtectHome=true
PrivateTmp=true
ReadWritePaths={data} {log}

[Install]
WantedBy=multi-user.target
"""

WRAPPER = """#!/usr/bin/env bash
# Generated by rjinstaller. Do not edit.
exec "{py}" "{entry}" app {name} "$@"
"""


def write_unit(p: Paths, manifest):
    p.unit.parent.mkdir(parents=True, exist_ok=True)
    p.unit.write_text(UNIT.format(
        desc=manifest["description"] or manifest["name"], name=p.name, code=p.code, env=p.env,
        venv=p.venv, entry=manifest["entrypoint"], data=p.data, log=p.log))


def write_wrapper(p: Paths):
    p.wrapper.parent.mkdir(parents=True, exist_ok=True)
    p.wrapper.write_text(WRAPPER.format(py=sys.executable, entry=ENTRY, name=p.name))
    os.chmod(p.wrapper, 0o755)


# ---------- install ----------
def find_remote(name):
    for a in github.discover():
        if a["name"] == name:
            return a
    raise RJError(f"App '{name}' not found on GitHub for the configured user/topics. See: rjinstaller list")


def install(name=None, repo_url=None, branch=None, assume_yes=False, overrides=None, boot=None):
    overrides = overrides or {}
    state = load_state()
    if name and not valid_name(name):
        raise RJError(f"Invalid app name '{name}'")
    if name in state:
        raise RJError(f"{name} is already installed (version {state[name]['version']}). Use: rjinstaller update {name}")
    if not repo_url:
        if not name:
            raise RJError("Give an app name or --repo URL")
        remote = find_remote(name)
        repo_url, branch = remote["repo_url"], remote["branch"]
    check_prereqs()

    OPT.mkdir(parents=True, exist_ok=True)
    tmp = OPT / f".rj-tmp-{os.getpid()}"
    shutil.rmtree(tmp, ignore_errors=True)
    created = []
    try:
        info(f"Downloading {repo_url}")
        github.git(["clone", *(["--branch", branch] if branch else []), repo_url, str(tmp / "app")],
                   url=repo_url, capture=True)
        manifest = github.read_manifest(tmp / "app")
        name = name or manifest["name"]
        if manifest["name"] != name:
            raise RJError(f"Manifest name '{manifest['name']}' does not match '{name}'")
        if name in state:
            raise RJError(f"{name} is already installed")
        branch = branch or github.git_out(["rev-parse", "--abbrev-ref", "HEAD"], cwd=tmp / "app")
        p = Paths(name)
        if p.opt.exists() or p.wrapper.exists() or p.unit.exists():
            raise RJError(f"{name} conflicts with an existing path ({p.opt}, {p.wrapper} or {p.unit}). Remove it first.")
        print()
        print(bold(f"{manifest['name']} {manifest['version']}") + f" - {manifest['description']}")

        cfg = gather_config(manifest, p, repo_url, branch, assume_yes, overrides, state)
        if boot is None:
            boot = ask_yes_no("Start automatically at system boot?", True, assume_yes)

        created.append(p.opt)
        p.opt.mkdir(parents=True)
        shutil.move(str(tmp / "app"), p.code)
        info("Creating virtual environment")
        run([sys.executable, "-m", "venv", p.venv])
        pip_install(p, manifest)

        ensure_user(name)
        for d in (p.data, p.log, p.etc):
            if not d.exists():
                created.append(d)
            d.mkdir(parents=True, exist_ok=True)
        chown(p.data, name, name, True)
        chown(p.log, name, name, True)
        write_env(p.env, cfg, header=f"# {name} configuration - edit with: {name} config")
        created.append(p.env)
        chown(p.env, "root", name)
        chown(p.etc, "root", name)

        write_unit(p, manifest)
        write_wrapper(p)
        created += [p.unit, p.wrapper]
        systemctl("daemon-reload")
        if boot:
            systemctl("enable", name)
        run_hook(p, manifest, "post_install")
        systemctl("start", name)

        state[name] = {
            "version": manifest["version"], "commit": github.git_out(["rev-parse", "HEAD"], cwd=p.code),
            "repo_url": repo_url, "branch": branch, "port": int(cfg["PORT"]), "boot": bool(boot),
            "installed_at": now(), "updated_at": now(),
        }
        save_state(state)
    except BaseException:
        warn("Installation failed - cleaning up")
        if name:
            systemctl("disable", name, check=False) if not TEST_MODE else None
        for path in reversed(created):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        systemctl("daemon-reload", check=False)
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    ok(f"{name} {manifest['version']} installed")
    host = "localhost" if cfg["HOST"] in ("127.0.0.1", "0.0.0.0") else cfg["HOST"]
    print(f"   URL:      http://{host}:{cfg['PORT']}")
    print(f"   Command:  {name} --help")
    print(f"   Config:   {p.env}")
    print(f"   Boot:     {'enabled' if boot else 'disabled'}")
    if TEST_MODE:
        warn("RJ_PREFIX test mode: systemd, users and permissions were skipped")


# ---------- update ----------
def app_cfg(name):
    state = load_state()
    if name not in state:
        raise RJError(f"{name} is not installed")
    p = Paths(name)
    env = read_env(p.env)
    return state, p, env


def backup_db(name, env, ver) -> Path | None:
    db = Path(env.get("DB_PATH", ""))
    if not env.get("DB_PATH") or not db.is_file():
        return None
    dest_dir = BACKUP_DIR / name
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{name}-{datetime.datetime.now():%Y%m%d-%H%M%S}-v{ver}.db"
    src = sqlite3.connect(db)
    dst = sqlite3.connect(dest)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    for old in sorted(dest_dir.glob("*.db"))[:-10]:
        old.unlink()
    return dest


def backups(name):
    return sorted((BACKUP_DIR / name).glob("*.db"))


def restore_db(name, file=None):
    state, p, env = app_cfg(name)
    files = backups(name)
    src = Path(file) if file else (files[-1] if files else None)
    if not src or not src.is_file():
        raise RJError("No backup found")
    was = is_active(name)
    systemctl("stop", name)
    shutil.copy2(src, env["DB_PATH"])
    chown(env["DB_PATH"], name, name)
    if was:
        systemctl("start", name)
    ok(f"Restored {src}")


def healthy(p: Paths, manifest, env, wait=12) -> bool:
    deadline = time.time() + wait
    time.sleep(2)
    url = None
    if manifest.get("health"):
        host = "127.0.0.1" if env.get("HOST") in (None, "0.0.0.0") else env["HOST"]
        url = f"http://{host}:{env.get('PORT')}{manifest['health']}"
    while True:
        if TEST_MODE:
            return True
        if is_active(p.name):
            if not url:
                return True
            try:
                with urllib.request.urlopen(url, timeout=3) as r:
                    if r.status < 400:
                        return True
            except Exception:
                pass
        if time.time() > deadline:
            return False
        time.sleep(1)


def update(name, check_only=False, quiet_if_current=False) -> bool:
    """Returns True if an update was available (and applied unless check_only)."""
    state, p, env = app_cfg(name)
    st = state[name]
    url = env.get("REPO_URL") or st["repo_url"]
    branch = env.get("REPO_BRANCH") or st["branch"]
    head = github.git_out(["rev-parse", "HEAD"], cwd=p.code)
    remote = github.remote_head(url, branch)
    if remote == head and url == st["repo_url"] and branch == st["branch"]:
        if not quiet_if_current:
            ok(f"{name} is up to date ({st['version']})")
        return False
    if check_only:
        info(f"{name}: update available ({st['version']} -> newer commit {remote[:7]})")
        return True

    info(f"Updating {name}")
    was_active = is_active(name)
    bak = backup_db(name, env, st["version"])
    if bak:
        ok(f"Database backed up to {bak}")
    systemctl("stop", name)
    try:
        github.git(["remote", "set-url", "origin", url], cwd=p.code)
        github.git(["fetch", url, branch], cwd=p.code, url=url)
        github.git(["reset", "--hard", "FETCH_HEAD"], cwd=p.code)
        manifest = github.read_manifest(p.code)
        if manifest["name"] != name:
            raise RJError("Manifest name changed - refusing update")
        pip_install(p, manifest)
        write_unit(p, manifest)
        systemctl("daemon-reload")
        run_hook(p, manifest, "post_update")
        if was_active:
            systemctl("start", name)
            if not healthy(p, manifest, env):
                raise RJError("Service did not become healthy after update")
    except BaseException as e:
        warn(f"Update failed ({e}) - rolling back")
        github.git(["reset", "--hard", head], cwd=p.code, check=False)
        try:
            old = github.read_manifest(p.code)
            pip_install(p, old)
            write_unit(p, old)
            systemctl("daemon-reload", check=False)
        except RJError:
            pass
        if bak:
            shutil.copy2(bak, env["DB_PATH"])
        if was_active:
            systemctl("start", name, check=False)
        raise RJError(f"Update of {name} failed and was rolled back") from None

    st.update(version=manifest["version"], commit=github.git_out(["rev-parse", "HEAD"], cwd=p.code),
              repo_url=url, branch=branch, updated_at=now())
    save_state(state)
    ok(f"{name} updated to {manifest['version']}")
    return True


# ---------- remove ----------
def remove(name, purge=None, assume_yes=False):
    state, p, env = app_cfg(name)
    if purge is None:
        purge = ask_yes_no(f"Also delete {name}'s config, database and logs?", False, assume_yes)
    systemctl("stop", name, check=False)
    systemctl("disable", name, check=False)
    p.unit.unlink(missing_ok=True)
    p.wrapper.unlink(missing_ok=True)
    systemctl("daemon-reload", check=False)
    shutil.rmtree(p.opt, ignore_errors=True)
    if purge:
        for d in (p.etc, p.data, p.log, BACKUP_DIR / name):
            shutil.rmtree(d, ignore_errors=True)
        if not TEST_MODE:
            run(["userdel", name], check=False, capture=True)
    del state[name]
    save_state(state)
    ok(f"{name} removed" + ("" if purge else f" (config kept in {p.etc}, data in {p.data})"))


# ---------- queries ----------
def status(name) -> dict:
    state, p, env = app_cfg(name)
    st = state[name]
    host = "localhost" if env.get("HOST") in (None, "127.0.0.1", "0.0.0.0") else env["HOST"]
    return {
        "name": name, "version": st["version"], "commit": st["commit"][:7],
        "active": is_active(name), "enabled": is_enabled(name),
        "url": f"http://{host}:{env.get('PORT', st['port'])}", "repo": f"{st['repo_url']} ({st['branch']})",
        "installed": st["installed_at"], "updated": st["updated_at"],
    }


def outdated() -> list:
    res = []
    for name, st in load_state().items():
        try:
            env = read_env(Paths(name).env)
            remote = github.remote_head(env.get("REPO_URL") or st["repo_url"], env.get("REPO_BRANCH") or st["branch"])
            res.append((name, st["version"], remote != st["commit"]))
        except RJError as e:
            warn(f"{name}: {e}")
            res.append((name, st["version"], None))
    return res


# ---------- self update ----------
def self_update(check_only=False):
    conf = load_conf()
    url, branch = conf["REPO_URL"], conf["REPO_BRANCH"]
    if not (INSTALL_DIR / ".git").exists():
        raise RJError(f"{INSTALL_DIR} is not a git checkout; reinstall with install.sh")
    head = github.git_out(["rev-parse", "HEAD"], cwd=INSTALL_DIR)
    remote = github.remote_head(url, branch)
    if head == remote:
        ok("rjinstaller is up to date")
        return False
    if check_only:
        info("rjinstaller update available")
        return True
    github.git(["fetch", url, branch], cwd=INSTALL_DIR, url=url)
    github.git(["reset", "--hard", "FETCH_HEAD"], cwd=INSTALL_DIR)
    ok(f"rjinstaller updated")
    return True
