# rjinstaller

Terminal app manager for my GitHub web apps. Install it once on a Linux PC, then browse, install, update and remove apps (e.g. `todoschedule`) from GitHub.

## Install the manager
```bash
curl -fsSL https://raw.githubusercontent.com/RJSenCode/rjinstaller/main/install.sh | sudo bash
```
Needs `git`, `python3` (3.9+), `python3-venv` and systemd (the script installs missing ones on apt/dnf/pacman systems).

## Use
```bash
rjinstaller                 # interactive terminal interface (arrow keys + Enter)
rjinstaller list            # apps available on GitHub
rjinstaller install todoschedule
rjinstaller installed       # what is installed, with versions
rjinstaller outdated        # which installed apps have updates
rjinstaller update --all
rjinstaller remove todoschedule
rjinstaller --help
```
After installing an app it has its own command: `todoschedule --help` (start, stop, restart, status, update, config, logs, enable, disable, backup, restore, version, uninstall).

## How apps are discovered
Repositories of GitHub user `RJSenCode` that have one of the topics `rjapp`, `webapp`, `linuxapp` **and** an `app.manifest.json` in the root. Change user/topics with `rjinstaller config`.
Private repos: `rjinstaller auth` stores a token (`/etc/rjinstaller/token`, root only).

## App manifest (`app.manifest.json`)
```json
{
  "name": "todoschedule",
  "version": "0.1.0",
  "description": "Todo and schedule web app",
  "entrypoint": "backend/app.py",
  "requirements": "requirements.txt",
  "default_port": 8080,
  "health": "/api/health",
  "config": [{"key": "ADMIN_PASSWORD", "prompt": "Admin password", "secret": true}],
  "hooks": {"post_install": "scripts/post_install.sh", "post_update": "scripts/migrate.sh"}
}
```
Required: `name`, `version`, `entrypoint`. The app must read `HOST`, `PORT`, `DB_PATH`, `LOG_LEVEL` and `SECRET_KEY` from environment variables.

## What gets created per app
| Path | Purpose |
|---|---|
| `/opt/<app>/app`, `/opt/<app>/venv` | code (git clone) and virtualenv |
| `/etc/<app>/<app>.env` | config (port, host, repo URL/branch, secrets) |
| `/var/lib/<app>/` | SQLite database; backups in `/var/lib/rjinstaller/backups/<app>/` |
| `/etc/systemd/system/<app>.service` | service (optional start at boot, default yes) |
| `/usr/local/bin/<app>` | per-app command (delegates to rjinstaller) |
| `/var/lib/rjinstaller/installed.json` | installed apps and versions |

Updates back up the database, pull the repo (URL/branch editable in the app's env file), reinstall requirements, restart, health-check and roll back automatically on failure.

## Development / testing
`RJ_PREFIX=/tmp/x` relocates all paths and skips systemd/users, so you can test without root:
```bash
RJ_PREFIX=/tmp/x bin/rjinstaller install --repo /path/to/app-repo -y
python3 -m unittest discover tests
```
