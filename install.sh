#!/usr/bin/env bash
# rjinstaller bootstrap: installs the rjinstaller command on this PC.
#   curl -fsSL https://raw.githubusercontent.com/RJSenCode/rjinstaller/main/install.sh | sudo bash
# Options (env vars): RJ_REPO_URL, RJ_BRANCH, RJ_GITHUB_USER
set -euo pipefail

REPO_URL="${RJ_REPO_URL:-https://github.com/RJSenCode/rjinstaller.git}"
BRANCH="${RJ_BRANCH:-main}"
GITHUB_USER="${RJ_GITHUB_USER:-RJSenCode}"
INSTALL_DIR="/opt/rjinstaller"
BIN="/usr/local/bin/rjinstaller"
CONF_DIR="/etc/rjinstaller"

say()  { printf '\033[36m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[32m ✔ \033[0m %s\n' "$*"; }
die()  { printf '\033[31m ✘ \033[0m %s\n' "$*" >&2; exit 1; }

if [[ $EUID -ne 0 ]]; then
    if command -v sudo >/dev/null 2>&1; then
        exec sudo -E bash "$0" "$@"
    fi
    die "Run as root (sudo)."
fi

[[ "$(uname -s)" == "Linux" ]] || die "Linux only."
command -v systemctl >/dev/null 2>&1 || die "systemd is required."

install_pkgs() {
    local pkgs=("$@")
    if command -v apt-get >/dev/null; then apt-get update -qq && apt-get install -y -qq "${pkgs[@]}"
    elif command -v dnf >/dev/null; then dnf install -y -q "${pkgs[@]}"
    elif command -v pacman >/dev/null; then pacman -Sy --noconfirm "${pkgs[@]}"
    else die "Install manually: ${pkgs[*]}"; fi
}

need=()
command -v git >/dev/null 2>&1 || need+=(git)
command -v python3 >/dev/null 2>&1 || need+=(python3)
if [[ ${#need[@]} -gt 0 ]]; then
    say "Installing: ${need[*]}"
    install_pkgs "${need[@]}"
fi
if ! python3 -c 'import venv, ensurepip' 2>/dev/null; then
    say "Installing python3 venv support"
    if command -v apt-get >/dev/null; then install_pkgs python3-venv; else die "Python venv module missing."; fi
fi
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' || die "Python 3.9+ required."

if [[ -d "$INSTALL_DIR/.git" ]]; then
    say "Updating existing installation"
    git -C "$INSTALL_DIR" fetch -q "$REPO_URL" "$BRANCH"
    git -C "$INSTALL_DIR" reset -q --hard FETCH_HEAD
else
    [[ -e "$INSTALL_DIR" ]] && die "$INSTALL_DIR exists and is not an rjinstaller checkout."
    say "Downloading rjinstaller"
    GIT_TERMINAL_PROMPT=0 git clone -q --branch "$BRANCH" "$REPO_URL" "$INSTALL_DIR"
fi

chmod 755 "$INSTALL_DIR/bin/rjinstaller"
ln -sf "$INSTALL_DIR/bin/rjinstaller" "$BIN"

mkdir -p "$CONF_DIR" /var/lib/rjinstaller
if [[ ! -f "$CONF_DIR/rjinstaller.conf" ]]; then
    cat > "$CONF_DIR/rjinstaller.conf" <<EOF
GITHUB_USER=$GITHUB_USER
TOPICS=rjapp,webapp,linuxapp
REPO_URL=$REPO_URL
REPO_BRANCH=$BRANCH
EOF
    chmod 644 "$CONF_DIR/rjinstaller.conf"
fi

ok "rjinstaller $(cat "$INSTALL_DIR/VERSION") installed"
echo "   Run:  rjinstaller          (interactive interface)"
echo "         rjinstaller --help   (all commands)"
