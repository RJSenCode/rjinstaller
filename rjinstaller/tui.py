"""Terminal user interface (curses). Falls back to the CLI help when curses is unavailable."""
import os
import subprocess
import sys

from . import apps, github
from .common import ENTRY, RJError, is_root, load_conf, load_state, version

try:
    import curses
except ImportError:  # pragma: no cover
    curses = None

BANNER = [
    r" ____      _ ___           _        _ _           ",
    r"|  _ \    | |_ _|_ __  ___| |_ __ _| | | ___ _ __ ",
    r"| |_) |_  | || || '_ \/ __| __/ _` | | |/ _ \ '__|",
    r"|  _ <| |_| || || | | \__ \ || (_| | | |  __/ |   ",
    r"|_| \_\\___/|___|_| |_|___/\__\__,_|_|_|\___|_|   ",
]


def _menu(stdscr, title, items, subtitle="", footer="↑/↓ move   Enter select   q / Esc back", start=0):
    curses.curs_set(0)
    curses.use_default_colors()
    for i, (fg, bg) in enumerate([(curses.COLOR_CYAN, -1), (curses.COLOR_BLACK, curses.COLOR_CYAN),
                                  (curses.COLOR_GREEN, -1), (curses.COLOR_YELLOW, -1), (curses.COLOR_RED, -1)], 1):
        curses.init_pair(i, fg, bg)
    idx = min(start, max(len(items) - 1, 0))
    top = 0
    while True:
        stdscr.erase()
        h, w = stdscr.getmaxyx()
        y = 0
        if h > len(BANNER) + 12 and w > 56:
            for line in BANNER:
                stdscr.addnstr(y, 2, line, w - 3, curses.color_pair(1) | curses.A_BOLD)
                y += 1
        else:
            stdscr.addnstr(y, 2, "RJ Installer", w - 3, curses.color_pair(1) | curses.A_BOLD)
            y += 1
        stdscr.addnstr(y, 2, f"v{version()}   {title}", w - 3, curses.A_BOLD)
        y += 1
        if subtitle:
            stdscr.addnstr(y, 2, subtitle, w - 3, curses.color_pair(4))
        y += 2
        visible = max(1, h - y - 2)
        if idx < top:
            top = idx
        elif idx >= top + visible:
            top = idx - visible + 1
        if not items:
            stdscr.addnstr(y, 4, "(nothing here)", w - 5, curses.color_pair(4))
        for n, item in enumerate(items[top:top + visible]):
            label, detail = item
            real = top + n
            text = f" {label}".ljust(26) + (f"  {detail}" if detail else "")
            attr = curses.color_pair(2) | curses.A_BOLD if real == idx else curses.A_NORMAL
            stdscr.addnstr(y + n, 2, text.ljust(w - 4), w - 4, attr)
        stdscr.addnstr(h - 1, 2, footer, w - 3, curses.color_pair(1))
        stdscr.refresh()
        k = stdscr.getch()
        if k in (curses.KEY_UP, ord("k")) and items:
            idx = (idx - 1) % len(items)
        elif k in (curses.KEY_DOWN, ord("j")) and items:
            idx = (idx + 1) % len(items)
        elif k in (curses.KEY_HOME,):
            idx = 0
        elif k in (curses.KEY_END,) and items:
            idx = len(items) - 1
        elif k in (10, 13, curses.KEY_ENTER) and items:
            return idx
        elif k in (ord("q"), 27):
            return None


def pick(title, items, **kw):
    return curses.wrapper(_menu, title, items, **kw)


def run_cmd(args, root=False):
    """Run a CLI command outside curses, then wait for Enter."""
    cmd = [sys.executable, str(ENTRY), *args]
    if root and not is_root():
        cmd = ["sudo", "-E", *cmd]
    os.system("clear")
    print("$ " + " ".join(cmd) + "\n")
    try:
        subprocess.run(cmd)
    except KeyboardInterrupt:
        pass
    input("\nPress Enter to return to the menu...")


def fetch_remote():
    os.system("clear")
    print("Fetching available apps from GitHub...")
    try:
        return github.discover()
    except RJError as e:
        print(f"\nError: {e}")
        input("\nPress Enter to continue...")
        return None


def app_menu(name, installed, remote=None):
    last = 0
    while True:
        state = load_state()
        if installed and name in state:
            s = state[name]
            active = apps.is_active(name)
            sub = f"{name} {s['version']} - {'running' if active else 'stopped'}"
            actions = [("Status", "status"), ("Start", "start"), ("Stop", "stop"), ("Restart", "restart"),
                       ("Update", "update"), ("View logs", "logs"), ("Remove", "remove")]
        else:
            sub = f"{name} {remote['version']} - not installed" if remote else name
            actions = [("Install", "install")]
        i = pick(f"App: {name}", [(a, "") for a, _ in actions], subtitle=sub, start=last)
        if i is None:
            return
        last = i
        act = actions[i][1]
        if act == "install":
            run_cmd(["install", name], root=True)
            return
        if act == "remove":
            run_cmd(["remove", name], root=True)
            return
        if act == "logs":
            os.system("clear")
            print(f"Following logs of {name} (Ctrl+C to stop)\n")
            try:
                run_cmd(["logs", name], root=True)
            except KeyboardInterrupt:
                pass
        elif act == "status":
            run_cmd(["status", name])
        else:
            run_cmd([act, name] if act != "update" else ["update", name], root=True)


def available_menu():
    apps_ = fetch_remote()
    if apps_ is None:
        return
    last = 0
    while True:
        state = load_state()
        items = [(a["name"], f"{a['version']:<8} {'[installed ' + state[a['name']]['version'] + ']' if a['name'] in state else ''} {a['description'][:40]}")
                 for a in apps_]
        i = pick("Available apps on GitHub", items, subtitle="Select an app to install or manage", start=last)
        if i is None:
            return
        last = i
        a = apps_[i]
        app_menu(a["name"], a["name"] in load_state(), a)


def installed_menu():
    last = 0
    while True:
        state = load_state()
        items = [(n, f"{s['version']:<8} {'running' if apps.is_active(n) else 'stopped'}") for n, s in sorted(state.items())]
        i = pick("Installed apps", items, subtitle="Select an app to manage", start=last)
        if i is None:
            return
        last = i
        app_menu(items[i][0], True)


def settings_menu():
    items = [("Show settings", ""), ("Edit settings file", ""), ("Set GitHub token (private repos)", ""),
             ("Remove GitHub token", "")]
    last = 0
    while True:
        conf = load_conf()
        i = pick("Settings", items, subtitle=f"GitHub user: {conf['GITHUB_USER']}   topics: {conf['TOPICS']}", start=last)
        if i is None:
            return
        last = i
        [lambda: run_cmd(["config", "show"]), lambda: run_cmd(["config", "edit"], root=True),
         lambda: run_cmd(["auth"], root=True), lambda: run_cmd(["auth", "--clear"], root=True)][i]()


def main():
    if curses is None:
        from .cli import HELP
        print(HELP)
        return
    items = [("Available apps", "browse and install from GitHub"), ("Installed apps", "manage what is on this PC"),
             ("Check for updates", "compare installed apps with GitHub"), ("Update all apps", ""),
             ("Settings", "GitHub user, topics, token"), ("Update rjinstaller", ""), ("Quit", "")]
    last = 0
    while True:
        n = len(load_state())
        i = pick("Main menu", items, subtitle=f"{n} app(s) installed" + ("" if is_root() else "   (sudo asked when needed)"),
                 start=last, footer="↑/↓ move   Enter select   q quit")
        if i is None or items[i][0] == "Quit":
            os.system("clear")
            return
        last = i
        [available_menu, installed_menu, lambda: run_cmd(["outdated"]),
         lambda: run_cmd(["update", "--all"], root=True), settings_menu,
         lambda: run_cmd(["self-update"], root=True)][i]()
