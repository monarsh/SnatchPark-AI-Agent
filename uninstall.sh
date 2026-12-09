#!/usr/bin/env bash
# SnatchPark AI Agent uninstaller.
# Usage: sudo ./uninstall.sh [--purge] [--yes]
#   default : remove the program and the service; keep config and memory.
#   --purge : also remove config (/etc/snatchpark), memory (/var/lib/snatchpark) and the system user.
#             If install.sh --local installed Ollama, --purge also removes Ollama and its models.
set -euo pipefail

APP_NAME="snatchpark"
APP_DIR="/opt/snatchpark"
CONF_DIR="/etc/snatchpark"
DATA_DIR="/var/lib/snatchpark"
BIN_FILE="/usr/local/bin/snatchpark"
UNIT_FILE="/etc/systemd/system/snatchpark.service"

PURGE=0
YES=0
info() { echo "[uninstall] $*"; }
fail() { echo "[uninstall] ERROR: $*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --purge) PURGE=1; shift ;;
    --yes|-y) YES=1; shift ;;
    -h|--help) sed -n '2,5p' "$0"; exit 0 ;;
    *) fail "unknown option: $1" ;;
  esac
done

[[ $EUID -eq 0 ]] || fail "run as root (use sudo)."

if [[ $YES -eq 0 ]]; then
  if [[ $PURGE -eq 1 ]]; then
    read -r -p "Remove SnatchPark AND delete all config and shared memory? [y/N] " answer
  else
    read -r -p "Remove SnatchPark (config and memory are kept)? [y/N] " answer
  fi
  [[ "$answer" =~ ^[Yy]$ ]] || { info "Cancelled."; exit 0; }
fi

if command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]]; then
  systemctl disable --now snatchpark.service 2>/dev/null || true
fi
pkill -u "$APP_NAME" -f "snatchpark serve" 2>/dev/null || true
rm -f "$UNIT_FILE"
if command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]]; then
  systemctl daemon-reload || true
fi

rm -f "$BIN_FILE"
rm -rf "$APP_DIR"
info "Program and service removed."

if [[ $PURGE -eq 1 ]]; then
  if [[ -f "${CONF_DIR}/.ollama-installed-by-snatchpark" ]]; then
    info "Removing Ollama and its models (installed by SnatchPark) ..."
    if command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]]; then
      systemctl disable --now ollama.service 2>/dev/null || true
    fi
    pkill -f "ollama serve" 2>/dev/null || true
    rm -rf /etc/systemd/system/ollama.service /etc/systemd/system/ollama.service.d
    rm -rf /usr/local/bin/ollama /usr/bin/ollama /usr/local/lib/ollama /usr/lib/ollama /usr/share/ollama /var/log/ollama.log
    userdel ollama 2>/dev/null || true
    groupdel ollama 2>/dev/null || true
    if command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]]; then
      systemctl daemon-reload || true
    fi
  elif [[ -f /etc/systemd/system/ollama.service.d/snatchpark.conf ]]; then
    rm -f /etc/systemd/system/ollama.service.d/snatchpark.conf
    info "Kept Ollama (it was installed before SnatchPark). Removed the SnatchPark settings for it."
  fi
  rm -rf "$CONF_DIR" "$DATA_DIR"
  if id -u "$APP_NAME" >/dev/null 2>&1; then
    userdel "$APP_NAME" 2>/dev/null || true
  fi
  info "Config, shared memory and system user removed."
else
  info "Kept config ${CONF_DIR} and memory ${DATA_DIR}. Use --purge to delete them."
fi
