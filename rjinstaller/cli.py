"""Command line interface of rjinstaller and of the per-app commands (<app> --help)."""
import argparse
import json
import os
import shutil
import sys

from . import apps, github
from .common import (CONF_FILE, TEST_MODE, TOKEN_FILE, RJError, bold, ensure_root, err, info, is_root,
                     load_conf, load_state, load_token, ok, read_env, run, sudo_prefix, valid_name,
                     version, warn, write_env)

HELP = f"""{bold('rjinstaller')} {version()} - install and manage your GitHub web apps

Usage: rjinstaller [command] [options]

Commands:
  (no command)                Open the interactive terminal interface
  list                        Show apps available on GitHub (not installed shown too)
  installed                   Show installed apps and their versions
  outdated                    Check installed apps for newer versions
  install <app>               Install an app   [--repo URL] [--branch B] [--set KEY=VAL] [--boot|--no-boot] [-y]
  update [app|--all]          Update an app or all apps   [--check]
  remove <app>                Remove an app   [--purge] [-y]
  status [app]                Show status of one or all apps
  start|stop|restart <app>    Control an app's service
  logs <app>                  Follow an app's logs
  config [show|edit|set K V]  Show / edit rjinstaller settings (GitHub user, topics, repo)
  auth [--clear]              Store (or clear) a GitHub token for private repositories
  self-update [--check]       Update rjinstaller itself
  -v, --version               Print version
  -h, --help                  Show this help

Installed apps also get their own command, e.g.:  <app> --help
"""


def need_root():
    ensure_root()


def fmt_table(rows, header):
    rows = [header] + rows
    widths = [max(len(str(r[i])) for r in rows) for i in range(len(header))]
    lines = ["  ".join(str(c).ljust(widths[i]) for i, c in enumerate(r)).rstrip() for r in rows]
    lines.insert(1, "  ".join("-" * w for w in widths))
    return "\n".join(lines)


def cmd_list(_a):
    state = load_state()
    avail = github.discover()
    if not avail:
        warn("No apps found. Check topics/user with: rjinstaller config")
    rows = []
    for a in avail:
        inst = state.get(a["name"])
        flag = "installed " + inst["version"] if inst else "-"
        rows.append((a["name"], a["version"], flag, "private" if a["private"] else "public", a["description"][:50]))
    if rows:
        print(fmt_table(rows, ("APP", "LATEST", "LOCAL", "REPO", "DESCRIPTION")))


def cmd_installed(_a):
    state = load_state()
    if not state:
        print("No apps installed.")
        return
    rows = []
    for n, s in sorted(state.items()):
        st = apps.status(n)
        rows.append((n, s["version"], s["commit"][:7], "running" if st["active"] else "stopped",
                     "yes" if st["enabled"] else "no", st["url"]))
    print(fmt_table(rows, ("APP", "VERSION", "COMMIT", "STATE", "BOOT", "URL")))


def cmd_outdated(_a):
    res = apps.outdated()
    if not res:
        print("No apps installed.")
        return
    print(fmt_table([(n, v, {True: "update available", False: "up to date", None: "unknown"}[o]) for n, v, o in res],
                    ("APP", "VERSION", "STATE")))


def parse_sets(pairs):
    out = {}
    for p in pairs or []:
        if "=" not in p:
            raise RJError(f"--set expects KEY=VALUE, got {p!r}")
        k, v = p.split("=", 1)
        out[k] = v
    return out


def cmd_install(a):
    need_root()
    boot = True if a.boot else (False if a.no_boot else None)
    apps.install(a.app, a.repo, a.branch, a.yes, parse_sets(a.set), boot)


def cmd_update(a):
    if not a.check:
        need_root()
    names = sorted(load_state()) if a.all or not a.app else [a.app]
    if not names:
        print("No apps installed.")
    for n in names:
        try:
            apps.update(n, check_only=a.check)
        except RJError as e:
            err(str(e))
            if not (a.all or not a.app):
                raise


def cmd_remove(a):
    need_root()
    apps.remove(a.app, purge=True if a.purge else None, assume_yes=a.yes)


def cmd_status(a):
    names = [a.app] if a.app else sorted(load_state())
    if not names:
        print("No apps installed.")
    for n in names:
        print_status(apps.status(n))


def print_status(s):
    print(bold(s["name"]), s["version"], f"({s['commit']})")
    print(f"  state:     {'running' if s['active'] else 'stopped'}   boot: {'enabled' if s['enabled'] else 'disabled'}")
    print(f"  url:       {s['url']}")
    print(f"  repo:      {s['repo']}")
    print(f"  installed: {s['installed']}   updated: {s['updated']}")


def service(name, action):
    if name not in load_state():
        raise RJError(f"{name} is not installed")
    need_root()
    if TEST_MODE:
        warn(f"test mode: would {action} {name}")
        return
    apps.systemctl(action, name)
    ok(f"{name}: {action} done")


def cmd_service(a):
    service(a.app, a.command)


def logs(name, extra=()):
    if name not in load_state():
        raise RJError(f"{name} is not installed")
    run([*sudo_prefix(), "journalctl", "-u", name, "-f", "-n", "100", *extra], check=False)


def cmd_logs(a):
    logs(a.app)


def cmd_config(a):
    sub = a.args[0] if a.args else "show"
    conf = load_conf()
    if sub == "show":
        print(f"# {CONF_FILE}")
        for k, v in conf.items():
            print(f"{k}={v}")
    elif sub == "set":
        if len(a.args) != 3 or a.args[1] not in conf:
            raise RJError(f"Usage: rjinstaller config set <{'|'.join(conf)}> <value>")
        need_root()
        conf[a.args[1]] = a.args[2]
        write_env(CONF_FILE, conf, mode=0o644)
        ok("Saved")
    elif sub == "edit":
        need_root()
        if not CONF_FILE.exists():
            write_env(CONF_FILE, conf, mode=0o644)
        run([os.environ.get("EDITOR", "nano" if shutil.which("nano") else "vi"), CONF_FILE], check=False)
    else:
        raise RJError("Usage: rjinstaller config [show|edit|set KEY VALUE]")


def cmd_auth(a):
    need_root()
    if a.clear:
        TOKEN_FILE.unlink(missing_ok=True)
        ok("Token removed")
        return
    import getpass
    print("Create a token at https://github.com/settings/tokens (classic: 'repo' scope, or fine-grained: Contents read-only).")
    tok = getpass.getpass("GitHub token (hidden): ").strip()
    if not tok:
        raise RJError("No token entered")
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(tok + "\n")
    os.chmod(TOKEN_FILE, 0o600)
    ok(f"Token saved to {TOKEN_FILE} (root only)")


def cmd_self_update(a):
    if not a.check:
        need_root()
    apps.self_update(a.check)


def cmd_tui(_a):
    from . import tui
    tui.main()


# ---------- per-app commands: `<app> ...` ----------
def app_help(name):
    return f"""{bold(name)} - installed with rjinstaller

Usage: {name} <command>

Commands:
  start | --start              Start the service
  stop | --stop                Stop the service
  restart | --restart          Restart the service
  status | --status            Show state, version, URL
  update | -u | --update       Update from GitHub  [--check]
  config | --config            Edit the config file, then offer a restart
  logs | -l | --logs           Follow the logs
  enable | disable             Enable / disable start at boot
  backup                       Back up the database now
  restore [file]               Restore the latest (or given) database backup
  version | -v | --version     Print installed version
  uninstall                    Remove the app   [--purge]
  help | -h | --help           This help
"""


def app_main(name, argv):
    if not valid_name(name) or name not in load_state():
        raise RJError(f"{name} is not installed")
    cmd = argv[0].lstrip("-") if argv else "help"
    cmd = {"u": "update", "l": "logs", "v": "version", "h": "help"}.get(cmd, cmd)
    rest = argv[1:]
    if cmd == "help":
        print(app_help(name))
    elif cmd in ("start", "stop", "restart", "enable", "disable"):
        service(name, cmd)
    elif cmd == "status":
        print_status(apps.status(name))
    elif cmd == "update":
        check = "--check" in rest
        if not check:
            need_root()
        apps.update(name, check_only=check)
    elif cmd == "config":
        need_root()
        _, p, _env = apps.app_cfg(name)
        run([os.environ.get("EDITOR", "nano" if shutil.which("nano") else "vi"), p.env], check=False)
        from .common import ask_yes_no
        if ask_yes_no("Restart now to apply changes?", True):
            service(name, "restart")
    elif cmd == "logs":
        logs(name)
    elif cmd == "backup":
        need_root()
        _, _p, env = apps.app_cfg(name)
        b = apps.backup_db(name, env, load_state()[name]["version"])
        ok(f"Backup: {b}") if b else warn("No database to back up yet")
    elif cmd == "restore":
        need_root()
        apps.restore_db(name, rest[0] if rest else None)
    elif cmd == "version":
        print(f"{name} {load_state()[name]['version']}")
    elif cmd == "uninstall":
        need_root()
        apps.remove(name, purge=True if "--purge" in rest else None)
    else:
        raise RJError(f"Unknown command '{argv[0]}'. Try: {name} --help")


# ---------- entry ----------
def build_parser():
    p = argparse.ArgumentParser(prog="rjinstaller", add_help=False)
    p.add_argument("-h", "--help", action="store_true")
    p.add_argument("-v", "--version", action="store_true")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("list").set_defaults(fn=cmd_list)
    sub.add_parser("installed").set_defaults(fn=cmd_installed)
    sub.add_parser("outdated").set_defaults(fn=cmd_outdated)
    s = sub.add_parser("install")
    s.add_argument("app", nargs="?")
    s.add_argument("--repo")
    s.add_argument("--branch")
    s.add_argument("--set", action="append")
    s.add_argument("--boot", action="store_true")
    s.add_argument("--no-boot", action="store_true")
    s.add_argument("-y", "--yes", action="store_true")
    s.set_defaults(fn=cmd_install)
    s = sub.add_parser("update")
    s.add_argument("app", nargs="?")
    s.add_argument("--all", action="store_true")
    s.add_argument("--check", action="store_true")
    s.set_defaults(fn=cmd_update)
    s = sub.add_parser("remove")
    s.add_argument("app")
    s.add_argument("--purge", action="store_true")
    s.add_argument("-y", "--yes", action="store_true")
    s.set_defaults(fn=cmd_remove)
    s = sub.add_parser("status")
    s.add_argument("app", nargs="?")
    s.set_defaults(fn=cmd_status)
    for c in ("start", "stop", "restart"):
        s = sub.add_parser(c)
        s.add_argument("app")
        s.set_defaults(fn=cmd_service, command=c)
    s = sub.add_parser("logs")
    s.add_argument("app")
    s.set_defaults(fn=cmd_logs)
    s = sub.add_parser("config")
    s.add_argument("args", nargs="*")
    s.set_defaults(fn=cmd_config)
    s = sub.add_parser("auth")
    s.add_argument("--clear", action="store_true")
    s.set_defaults(fn=cmd_auth)
    s = sub.add_parser("self-update")
    s.add_argument("--check", action="store_true")
    s.set_defaults(fn=cmd_self_update)
    sub.add_parser("tui").set_defaults(fn=cmd_tui)
    return p


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if argv[:1] == ["app"]:
            if len(argv) < 2:
                raise RJError("Usage: rjinstaller app <name> <command>")
            app_main(argv[1], argv[2:])
            return 0
        args = build_parser().parse_args(argv)
        if args.help:
            print(HELP)
        elif args.version:
            print(f"rjinstaller {version()}")
        elif not args.cmd:
            if sys.stdin.isatty() and sys.stdout.isatty():
                cmd_tui(args)
            else:
                print(HELP)
        else:
            args.fn(args)
        return 0
    except RJError as e:
        err(str(e))
        return 1
    except KeyboardInterrupt:
        print()
        return 130
