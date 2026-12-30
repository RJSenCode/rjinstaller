"""Shared paths, logging helpers, config/state storage and process helpers."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
INSTALL_DIR = PKG_DIR.parent
ENTRY = INSTALL_DIR / "bin" / "rjinstaller"

# RJ_PREFIX relocates every system path; used for testing without root/systemd.
PREFIX = os.environ.get("RJ_PREFIX", "")
TEST_MODE = bool(PREFIX)


def P(path: str) -> Path:
    return Path(PREFIX + path)


OPT = P("/opt")
ETC = P("/etc")
VAR = P("/var/lib")
LOG = P("/var/log")
BIN = P("/usr/local/bin")
SYSTEMD = P("/etc/systemd/system")

CONF_FILE = ETC / "rjinstaller" / "rjinstaller.conf"
TOKEN_FILE = ETC / "rjinstaller" / "token"
STATE_FILE = VAR / "rjinstaller" / "installed.json"
BACKUP_DIR = VAR / "rjinstaller" / "backups"

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
RESERVED_NAMES = {"rjinstaller", "app", "root", "bin", "etc", "sys"}

DEFAULT_CONF = {
    "GITHUB_USER": "RJSenCode",
    "TOPICS": "rjapp,webapp,linuxapp",
    "REPO_URL": "https://github.com/RJSenCode/rjinstaller.git",
    "REPO_BRANCH": "main",
}


def version() -> str:
    try:
        return (INSTALL_DIR / "VERSION").read_text().strip()
    except OSError:
        return "unknown"


class RJError(Exception):
    pass


# ---------- output ----------
_C = sys.stdout.isatty()


def _c(code, s):
    return f"\033[{code}m{s}\033[0m" if _C else s


def info(msg):
    print(_c("36", "==>"), msg)


def ok(msg):
    print(_c("32", " ✔ "), msg)


def warn(msg):
    print(_c("33", " ! "), msg, file=sys.stderr)


def err(msg):
    print(_c("31", " ✘ "), msg, file=sys.stderr)


def bold(s):
    return _c("1", s)


# ---------- prompts ----------
def ask(prompt, default="", secret=False, assume_yes=False):
    if assume_yes or not sys.stdin.isatty():
        return default
    import getpass
    suffix = f" [{default}]" if default and not secret else ""
    try:
        val = (getpass.getpass if secret else input)(f"{prompt}{suffix}: ")
    except EOFError:
        return default
    return val.strip() or default


def ask_yes_no(prompt, default=True, assume_yes=False):
    if assume_yes or not sys.stdin.isatty():
        return default
    hint = "Y/n" if default else "y/N"
    while True:
        try:
            v = input(f"{prompt} [{hint}]: ").strip().lower()
        except EOFError:
            return default
        if not v:
            return default
        if v in ("y", "yes"):
            return True
        if v in ("n", "no"):
            return False


# ---------- env-style files ----------
def read_env(path: Path) -> dict:
    data = {}
    if not Path(path).exists():
        return data
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            q = v[0]
            v = v[1:-1]
            if q == '"':
                v = v.replace('\\"', '"').replace("\\\\", "\\")
        data[k.strip()] = v
    return data


def format_env_value(v: str) -> str:
    if re.search(r"[\s#\"'\\]", v) or v == "":
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return v


def write_env(path: Path, data: dict, header="", mode=0o640):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [header] if header else []
    lines += [f"{k}={format_env_value(str(v))}" for k, v in data.items()]
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("\n".join(lines) + "\n")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def load_conf() -> dict:
    conf = dict(DEFAULT_CONF)
    conf.update(read_env(CONF_FILE))
    return conf


def load_token() -> str:
    env = os.environ.get("RJ_GITHUB_TOKEN")
    if env:
        return env.strip()
    try:
        return TOKEN_FILE.read_text().strip()
    except OSError:
        return ""


# ---------- installed-app state ----------
def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_state(state: dict):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, STATE_FILE)


def valid_name(name: str) -> bool:
    return bool(NAME_RE.match(name or "")) and name not in RESERVED_NAMES


# ---------- processes / privileges ----------
def is_root() -> bool:
    return TEST_MODE or os.geteuid() == 0


def sudo_prefix() -> list:
    return [] if is_root() else ["sudo"]


def ensure_root():
    """Re-run the current command through sudo when not root."""
    if is_root():
        return
    if not shutil_which("sudo"):
        raise RJError("This action needs root and sudo is not available. Run as root.")
    os.execvp("sudo", ["sudo", "-E", sys.executable, str(ENTRY), *sys.argv[1:]])


def shutil_which(cmd):
    import shutil
    return shutil.which(cmd)


def run(cmd, cwd=None, check=True, capture=False, env=None, quiet=False):
    try:
        r = subprocess.run(
            [str(c) for c in cmd], cwd=cwd, env=env, text=True,
            stdout=subprocess.PIPE if (capture or quiet) else None,
            stderr=subprocess.STDOUT if (capture or quiet) else None,
        )
    except FileNotFoundError:
        raise RJError(f"Command not found: {cmd[0]}")
    if check and r.returncode != 0:
        out = (r.stdout or "").strip()
        raise RJError(f"Command failed ({r.returncode}): {' '.join(map(str, cmd))}\n{out}")
    return r
