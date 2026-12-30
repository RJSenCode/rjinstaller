"""GitHub discovery, git helpers and manifest handling."""
import base64
import json
import os
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .common import RJError, load_conf, load_token, run, valid_name, version

MANIFEST = "app.manifest.json"
API = "https://api.github.com"


# ---------- git ----------
def git_env():
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def git_auth_args(url: str) -> list:
    token = load_token()
    if token and url.startswith("https://github.com/"):
        b = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        return ["-c", f"http.extraHeader=Authorization: Basic {b}"]
    return []


def git(args, cwd=None, url="", check=True, capture=True):
    cmd = ["git", *git_auth_args(url), *args]
    return run(cmd, cwd=cwd, env=git_env(), check=check, capture=capture)


def git_out(args, cwd=None, url="") -> str:
    return git(args, cwd=cwd, url=url).stdout.strip()


def remote_head(url: str, branch: str) -> str:
    out = git_out(["ls-remote", url, f"refs/heads/{branch}"], url=url)
    if not out:
        raise RJError(f"Branch '{branch}' not found in {url}")
    return out.split()[0]


# ---------- manifest ----------
def parse_manifest(text: str) -> dict:
    try:
        m = json.loads(text)
    except ValueError as e:
        raise RJError(f"Invalid {MANIFEST}: {e}")
    for key in ("name", "version", "entrypoint"):
        if not isinstance(m.get(key), str) or not m[key]:
            raise RJError(f"{MANIFEST} is missing required field '{key}'")
    if not valid_name(m["name"]):
        raise RJError(f"Invalid app name '{m['name']}' (use a-z 0-9 _ -, max 32, not reserved)")
    ep = m["entrypoint"]
    if ep.startswith("/") or ".." in Path(ep).parts:
        raise RJError("entrypoint must be a relative path inside the repository")
    m.setdefault("description", "")
    m.setdefault("requirements", "requirements.txt")
    m.setdefault("default_port", 8080)
    m.setdefault("config", [])
    m.setdefault("hooks", {})
    return m


def read_manifest(app_dir: Path) -> dict:
    f = Path(app_dir) / MANIFEST
    if not f.exists():
        raise RJError(f"{MANIFEST} not found in repository")
    return parse_manifest(f.read_text())


# ---------- GitHub API ----------
def api_get(path: str, accept="application/vnd.github+json"):
    req = urllib.request.Request(API + path if path.startswith("/") else path)
    req.add_header("Accept", accept)
    req.add_header("User-Agent", f"rjinstaller/{version()}")
    token = load_token()
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read().decode()
    except urllib.error.HTTPError as e:
        if e.code == 403 and e.headers.get("X-RateLimit-Remaining") == "0":
            raise RJError("GitHub API rate limit reached. Add a token with: rjinstaller auth")
        if e.code == 404:
            return None
        raise RJError(f"GitHub API error {e.code} for {path}")
    except (urllib.error.URLError, TimeoutError) as e:
        raise RJError(f"Cannot reach GitHub: {e}")


def list_repos(user: str) -> list:
    # With a token, /user/repos also returns the owner's private repositories.
    if load_token():
        try:
            own = _paged("/user/repos?affiliation=owner&per_page=100")
            own = [r for r in own if r["owner"]["login"].lower() == user.lower()]
            if own:
                return own
        except RJError:
            pass
    return _paged(f"/users/{user}/repos?per_page=100&type=owner", missing=f"GitHub user '{user}' not found")


def _paged(path, missing="Not found"):
    repos, page = [], 1
    while True:
        raw = api_get(f"{path}&page={page}")
        if raw is None:
            raise RJError(missing)
        chunk = json.loads(raw)
        repos += chunk
        if len(chunk) < 100:
            return repos
        page += 1


def remote_manifest(full_name: str, branch: str):
    raw = api_get(f"/repos/{full_name}/contents/{MANIFEST}?ref={branch}",
                  accept="application/vnd.github.raw+json")
    return parse_manifest(raw) if raw else None


def discover() -> list:
    """Return installable apps: repos of the user carrying a configured topic and a manifest."""
    conf = load_conf()
    topics = {t.strip().lower() for t in conf["TOPICS"].split(",") if t.strip()}
    own = Path(conf["REPO_URL"]).stem
    repos = [r for r in list_repos(conf["GITHUB_USER"])
             if not r.get("archived") and r["name"] != own
             and topics & {t.lower() for t in r.get("topics", [])}]

    def probe(r):
        try:
            m = remote_manifest(r["full_name"], r["default_branch"])
        except (RJError, ValueError):
            return None
        if not m:
            return None
        return {"name": m["name"], "version": m["version"], "description": m["description"] or r.get("description") or "",
                "repo_url": r["clone_url"], "branch": r["default_branch"], "private": r.get("private", False),
                "manifest": m}

    with ThreadPoolExecutor(max_workers=8) as ex:
        apps = [a for a in ex.map(probe, repos) if a]
    return sorted(apps, key=lambda a: a["name"])
