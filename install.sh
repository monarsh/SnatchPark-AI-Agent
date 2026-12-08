#!/usr/bin/env bash
# SnatchPark AI Agent installer for headless Debian (Intel/AMD x86_64).
# Usage: sudo ./install.sh [--openrouter-key KEY | --minimax-key KEY] [--port PORT] [--host HOST] [--model MODEL] [--no-start]
#   --openrouter-key : free models through OpenRouter, default NVIDIA Nemotron 3 Ultra (https://openrouter.ai/keys)
#   --minimax-key    : paid MiniMax API (https://platform.minimax.io)
set -euo pipefail

APP_NAME="snatchpark"
APP_DIR="/opt/snatchpark"
CONF_DIR="/etc/snatchpark"
CONF_FILE="${CONF_DIR}/snatchpark.env"
DATA_DIR="/var/lib/snatchpark"
BIN_FILE="/usr/local/bin/snatchpark"
UNIT_FILE="/etc/systemd/system/snatchpark.service"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

MINIMAX_KEY="${MINIMAX_API_KEY:-}"
OPENROUTER_KEY="${OPENROUTER_API_KEY:-}"
PORT=""
HOST=""
MODEL=""
START=1

info() { echo "[install] $*"; }
fail() { echo "[install] ERROR: $*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --minimax-key) MINIMAX_KEY="${2:-}"; shift 2 ;;
    --openrouter-key) OPENROUTER_KEY="${2:-}"; shift 2 ;;
    --port) PORT="${2:-}"; shift 2 ;;
    --host) HOST="${2:-}"; shift 2 ;;
    --model) MODEL="${2:-}"; shift 2 ;;
    --no-start) START=0; shift ;;
    -h|--help) sed -n '2,5p' "$0"; exit 0 ;;
    *) fail "unknown option: $1" ;;
  esac
done

[[ $EUID -eq 0 ]] || fail "run as root (use sudo)."
[[ -n "$MINIMAX_KEY" && -n "$OPENROUTER_KEY" ]] && fail "use --minimax-key or --openrouter-key, not both."
[[ -f "${SRC_DIR}/snatchpark/__init__.py" ]] || fail "run this script from the repository folder."

if [[ -r /etc/os-release ]]; then
  . /etc/os-release
  [[ "${ID:-}" == "debian" || "${ID_LIKE:-}" == *debian* ]] || info "WARNING: this OS is '${ID:-unknown}', not Debian. Continuing."
fi
ARCH="$(uname -m)"
[[ "$ARCH" == "x86_64" ]] || info "WARNING: CPU architecture is ${ARCH}, not x86_64. Continuing."

# 1. Dependencies: Python 3.9+ only (the agent uses the standard library).
if ! command -v python3 >/dev/null 2>&1; then
  info "Installing python3 ..."
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 ca-certificates
fi
python3 -c 'import sys, sqlite3; sys.exit(0 if sys.version_info >= (3, 9) else 1)' \
  || fail "Python 3.9 or newer with sqlite3 is required."

# 2. System user.
if ! id -u "$APP_NAME" >/dev/null 2>&1; then
  info "Creating system user ${APP_NAME} ..."
  useradd --system --home-dir "$DATA_DIR" --no-create-home --shell /usr/sbin/nologin "$APP_NAME"
fi

# 3. Application files.
info "Copying application to ${APP_DIR} ..."
rm -rf "${APP_DIR}/snatchpark"
mkdir -p "$APP_DIR"
cp -r "${SRC_DIR}/snatchpark" "${APP_DIR}/"
cp "${SRC_DIR}/VERSION" "${SRC_DIR}/uninstall.sh" "$APP_DIR/"
find "$APP_DIR" -name '__pycache__' -type d -prune -exec rm -rf {} +
chown -R root:root "$APP_DIR"
chmod -R u=rwX,go=rX "$APP_DIR"
chmod 755 "${APP_DIR}/uninstall.sh"

# 4. Data folder (shared memory database).
mkdir -p "$DATA_DIR"
chown "$APP_NAME:$APP_NAME" "$DATA_DIR"
chmod 750 "$DATA_DIR"

# 5. Config file. An existing config is kept; only given options are updated.
mkdir -p "$CONF_DIR"
set_conf() {  # set_conf KEY VALUE
  local key="$1" value="$2"
  python3 - "$CONF_FILE" "$key" "$value" <<'PY'
import sys
path, key, value = sys.argv[1:4]
lines = open(path, encoding="utf-8").read().splitlines()
out, done = [], False
for line in lines:
    if line.split("=", 1)[0].strip() == key and not line.lstrip().startswith("#"):
        out.append(f"{key}={value}"); done = True
    else:
        out.append(line)
if not done:
    out.append(f"{key}={value}")
open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")
PY
}
if [[ ! -f "$CONF_FILE" ]]; then
  info "Creating config ${CONF_FILE} ..."
  cp "${SRC_DIR}/snatchpark.env.example" "$CONF_FILE"
  set_conf AGENT_API_KEY "$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
else
  info "Keeping existing config ${CONF_FILE}."
fi
# Migration: OpenRouter ended the free MiniMax models (v0.3.0 defaults).
if grep -qE '^MINIMAX_MODEL=minimax/.*:free[[:space:]]*$' "$CONF_FILE"; then
  info "Free MiniMax models ended. Changing to nvidia/nemotron-3-ultra-550b-a55b:free ..."
  set_conf MINIMAX_MODEL "nvidia/nemotron-3-ultra-550b-a55b:free"
  set_conf MINIMAX_FALLBACK_MODELS "nvidia/nemotron-3.5-super-vl:free,nvidia/nemotron-3.5-lightning:free,openrouter/free"
fi
# Migration: MiniMax removed MiniMax-M2 from its API.
if grep -qE '^MINIMAX_MODEL=MiniMax-M2[[:space:]]*$' "$CONF_FILE"; then
  info "Changing MINIMAX_MODEL from MiniMax-M2 (removed by MiniMax) to MiniMax-M3 ..."
  set_conf MINIMAX_MODEL MiniMax-M3
fi
if [[ -n "$MINIMAX_KEY" ]]; then
  info "Provider: MiniMax API (paid)."
  set_conf MINIMAX_API_KEY "$MINIMAX_KEY"
  set_conf MINIMAX_BASE_URL "https://api.minimax.io/v1"
  set_conf MINIMAX_MODEL "MiniMax-M3"
  set_conf MINIMAX_FALLBACK_MODELS "MiniMax-M4,MiniMax-M3,MiniMax-M2.7,MiniMax-M2.5"
fi
if [[ -n "$OPENROUTER_KEY" ]]; then
  info "Provider: OpenRouter, free models (default NVIDIA Nemotron 3 Ultra)."
  set_conf MINIMAX_API_KEY "$OPENROUTER_KEY"
  set_conf MINIMAX_BASE_URL "https://openrouter.ai/api/v1"
  set_conf MINIMAX_MODEL "nvidia/nemotron-3-ultra-550b-a55b:free"
  set_conf MINIMAX_FALLBACK_MODELS "nvidia/nemotron-3.5-super-vl:free,nvidia/nemotron-3.5-lightning:free,openrouter/free"
fi
[[ -n "$PORT" ]] && set_conf AGENT_PORT "$PORT"
[[ -n "$HOST" ]] && set_conf AGENT_HOST "$HOST"
[[ -n "$MODEL" ]] && set_conf MINIMAX_MODEL "$MODEL"
chown "root:$APP_NAME" "$CONF_DIR" "$CONF_FILE"
chmod 750 "$CONF_DIR"
chmod 640 "$CONF_FILE"

# 6. Command wrapper.
cat > "$BIN_FILE" <<EOF
#!/bin/sh
export PYTHONPATH="${APP_DIR}"
exec python3 -m snatchpark "\$@"
EOF
chmod 755 "$BIN_FILE"

# 7. systemd service.
HAS_SYSTEMD=0
if [[ -d /run/systemd/system ]] && command -v systemctl >/dev/null 2>&1; then
  HAS_SYSTEMD=1
fi
cat > "$UNIT_FILE" <<EOF
[Unit]
Description=SnatchPark AI Agent (MiniMax) - web chat and API
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${APP_NAME}
Group=${APP_NAME}
Environment=PYTHONPATH=${APP_DIR}
Environment=PYTHONUNBUFFERED=1
Environment=SNATCHPARK_CONFIG=${CONF_FILE}
ExecStart=/usr/bin/env python3 -m snatchpark serve
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
ReadWritePaths=${DATA_DIR}

[Install]
WantedBy=multi-user.target
EOF

if [[ $HAS_SYSTEMD -eq 1 ]]; then
  systemctl daemon-reload
  if [[ $START -eq 1 ]]; then
    systemctl enable --now snatchpark.service
    systemctl restart snatchpark.service
  else
    systemctl enable snatchpark.service
  fi
else
  info "systemd not found: start the agent with:  sudo -u ${APP_NAME} SNATCHPARK_CONFIG=${CONF_FILE} ${BIN_FILE} serve"
fi

# 8. Summary.
conf_get() { grep -E "^$1=" "$CONF_FILE" | tail -1 | cut -d= -f2- || true; }
CONF_PORT="$(conf_get AGENT_PORT)"
CONF_KEY="$(conf_get AGENT_API_KEY)"
CONF_MM="$(conf_get MINIMAX_API_KEY)"
IP="$( (hostname -I 2>/dev/null || true) | awk '{print $1}')"
echo
info "SnatchPark AI Agent $(cat "${APP_DIR}/VERSION") is installed."
info "Web chat : http://${IP:-SERVER_IP}:${CONF_PORT:-8088}/"
info "API      : http://${IP:-SERVER_IP}:${CONF_PORT:-8088}/api/chat"
info "API key  : ${CONF_KEY}"
info "Config   : ${CONF_FILE}"
info "Memory   : ${DATA_DIR}/memory.db"
if [[ -z "$CONF_MM" ]]; then
  info "NEXT STEP: run the installer again with --openrouter-key KEY (free models) or --minimax-key KEY (paid MiniMax)."
fi
