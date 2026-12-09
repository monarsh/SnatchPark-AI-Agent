#!/usr/bin/env bash
# SnatchPark AI Agent installer for headless Debian (Intel/AMD x86_64).
# Usage: sudo ./install.sh [--local [--local-model M] | --openrouter-key KEY | --minimax-key KEY]
#                          [--port PORT] [--host HOST] [--model MODEL] [--no-start]
#   --local          : free local model on this CPU with Ollama, default granite4.2:3b (about 2 GB, 8 GB RAM is enough)
#   --local-model M  : Ollama model for --local (https://ollama.com/library)
#   --prune          : free disk space: delete every Ollama model except the agent's local model
#   --openrouter-key : free cloud models through OpenRouter, default NVIDIA Nemotron 3 Ultra (https://openrouter.ai/keys)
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
LOCAL=0
LOCAL_MODEL="granite4.2:3b"
PRUNE=0
OLD_LOCAL_MODEL=""
OLLAMA_URL="http://127.0.0.1:11434"
OLLAMA_MARKER="${CONF_DIR}/.ollama-installed-by-snatchpark"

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
    --local) LOCAL=1; shift ;;
    --local-model) LOCAL=1; LOCAL_MODEL="${2:-}"; shift 2 ;;
    --prune) PRUNE=1; shift ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) fail "unknown option: $1" ;;
  esac
done

[[ $EUID -eq 0 ]] || fail "run as root (use sudo)."
CHOICES=$(( LOCAL + (${#MINIMAX_KEY} > 0) + (${#OPENROUTER_KEY} > 0) ))
[[ $CHOICES -le 1 ]] || fail "use only one of --local, --openrouter-key and --minimax-key."
[[ -n "$LOCAL_MODEL" ]] || fail "--local-model needs a model name."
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
# Migration: v0.5.0 local model granite4.1:3b shows no thinking. Change to the default local model.
if [[ $CHOICES -eq 0 ]] && grep -qE '^MINIMAX_MODEL=granite4\.1:3b[[:space:]]*$' "$CONF_FILE" \
   && grep -qE '^MINIMAX_BASE_URL=http://127\.0\.0\.1:11434' "$CONF_FILE"; then
  info "Changing local model granite4.1:3b to ${LOCAL_MODEL} (shows its thinking) ..."
  LOCAL=1
  OLD_LOCAL_MODEL="granite4.1:3b"
fi
# Migration: MiniMax removed MiniMax-M2 from its API.
if grep -qE '^MINIMAX_MODEL=MiniMax-M2[[:space:]]*$' "$CONF_FILE"; then
  info "Changing MINIMAX_MODEL from MiniMax-M2 (removed by MiniMax) to MiniMax-M3 ..."
  set_conf MINIMAX_MODEL MiniMax-M3
fi
cloud_defaults() {  # settings for cloud models (undo the local settings)
  set_conf MINIMAX_TEMPERATURE 1.0
  set_conf LLM_TIMEOUT 120
  set_conf AGENT_MAX_HISTORY 20
}
if [[ -n "$MINIMAX_KEY" ]]; then
  info "Provider: MiniMax API (paid)."
  cloud_defaults
  set_conf MINIMAX_API_KEY "$MINIMAX_KEY"
  set_conf MINIMAX_BASE_URL "https://api.minimax.io/v1"
  set_conf MINIMAX_MODEL "MiniMax-M3"
  set_conf MINIMAX_FALLBACK_MODELS "MiniMax-M4,MiniMax-M3,MiniMax-M2.7,MiniMax-M2.5"
fi
if [[ -n "$OPENROUTER_KEY" ]]; then
  info "Provider: OpenRouter, free models (default NVIDIA Nemotron 3 Ultra)."
  cloud_defaults
  set_conf AUTO_FREE_MODELS true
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

# Free disk space: Ollama's GPU libraries are of no use without that GPU (about 2.5 GB for NVIDIA CUDA).
remove_gpu_libs() {
  local lib d
  lib="$(dirname "$(dirname "$(readlink -f "$(command -v ollama)")")")/lib/ollama"
  if ! command -v nvidia-smi >/dev/null 2>&1 && [[ ! -e /proc/driver/nvidia ]]; then
    for d in "$lib"/cuda_v*; do
      [[ -d "$d" ]] && { info "No NVIDIA GPU: removing $(du -sh "$d" | cut -f1) ${d}"; rm -rf "$d"; }
    done
  fi
  if [[ ! -e /dev/kfd ]]; then
    for d in "$lib"/rocm*; do
      [[ -d "$d" ]] && { info "No AMD GPU: removing $(du -sh "$d" | cut -f1) ${d}"; rm -rf "$d"; }
    done
  fi
  return 0
}

# 5b. Local model: install Ollama and download the model.
if [[ $LOCAL -eq 1 ]]; then
  MEM_GB=$(awk '/MemTotal/ {printf "%d", $2/1024/1024}' /proc/meminfo)
  [[ $MEM_GB -ge 6 ]] || info "WARNING: only ${MEM_GB} GB RAM. Use a smaller model, for example --local-model granite4:1b."
  if ! command -v ollama >/dev/null 2>&1; then
    info "Installing Ollama (https://ollama.com) ..."
    if ! command -v curl >/dev/null 2>&1 || ! command -v zstd >/dev/null 2>&1; then
      apt-get update -qq
      DEBIAN_FRONTEND=noninteractive apt-get install -y -qq curl ca-certificates zstd
    fi
    curl -fsSL https://ollama.com/install.sh | sh
    touch "$OLLAMA_MARKER"
  else
    info "Ollama is already installed: $(ollama --version 2>/dev/null | tail -1)"
  fi
  if [[ -d /run/systemd/system ]] && systemctl list-unit-files ollama.service >/dev/null 2>&1; then
    # Settings for a small server: local access only, one model, model kept in RAM, 8K context.
    mkdir -p /etc/systemd/system/ollama.service.d
    cat > /etc/systemd/system/ollama.service.d/snatchpark.conf <<EOF
[Service]
Environment=OLLAMA_HOST=127.0.0.1:11434
Environment=OLLAMA_KEEP_ALIVE=24h
Environment=OLLAMA_NUM_PARALLEL=1
Environment=OLLAMA_MAX_LOADED_MODELS=1
Environment=OLLAMA_CONTEXT_LENGTH=8192
EOF
    systemctl daemon-reload
    systemctl enable ollama.service >/dev/null 2>&1 || true
    systemctl restart ollama.service
  elif ! python3 -c "import urllib.request; urllib.request.urlopen('${OLLAMA_URL}/api/version', timeout=2)" 2>/dev/null; then
    info "systemd not found: starting 'ollama serve' in the background (log /var/log/ollama.log)."
    mkdir -p /usr/share/ollama/.ollama/models
    OLLAMA_HOST=127.0.0.1:11434 OLLAMA_KEEP_ALIVE=24h OLLAMA_CONTEXT_LENGTH=8192 \
      OLLAMA_MODELS=/usr/share/ollama/.ollama/models nohup ollama serve >/var/log/ollama.log 2>&1 &
  fi
  for _ in $(seq 1 60); do
    python3 -c "import urllib.request; urllib.request.urlopen('${OLLAMA_URL}/api/version', timeout=2)" 2>/dev/null && break
    sleep 1
  done
  info "Downloading model ${LOCAL_MODEL} (this can take some minutes) ..."
  ollama pull "$LOCAL_MODEL" 2>&1 | tr '\r' '\n' | sed 's/\x1b\[[0-9;?]*[A-Za-z]//g' \
    | grep -E '^(success|Error|error)' \
    || fail "cannot download ${LOCAL_MODEL}. Check the name at https://ollama.com/library"
  remove_gpu_libs
  if [[ -n "$OLD_LOCAL_MODEL" && "$OLD_LOCAL_MODEL" != "$LOCAL_MODEL" ]]; then
    info "Removing old model ${OLD_LOCAL_MODEL} ..."
    ollama rm "$OLD_LOCAL_MODEL" >/dev/null 2>&1 || true
  fi
  # Change the config only after the model is ready.
  info "Provider: local model ${LOCAL_MODEL} with Ollama (free, runs on this CPU)."
  set_conf MINIMAX_API_KEY ""
  set_conf MINIMAX_BASE_URL "${OLLAMA_URL}/v1"
  set_conf MINIMAX_MODEL "$LOCAL_MODEL"
  set_conf MINIMAX_FALLBACK_MODELS ""
  set_conf AUTO_FREE_MODELS false
  # A small CPU model: low temperature for stable tool calls, long timeout, short history for speed.
  set_conf MINIMAX_TEMPERATURE 0.2
  set_conf LLM_TIMEOUT 600
  set_conf AGENT_MAX_HISTORY 10
fi

# 5c. --prune: keep only the agent's local model.
if [[ $PRUNE -eq 1 ]]; then
  KEEP="$(grep -E '^MINIMAX_MODEL=' "$CONF_FILE" | tail -1 | cut -d= -f2-)"
  grep -qE '^MINIMAX_BASE_URL=http://(127\.0\.0\.1|localhost):11434' "$CONF_FILE" \
    || fail "--prune works only with a local model (use --local)."
  command -v ollama >/dev/null 2>&1 || fail "Ollama is not installed."
  [[ "$KEEP" == *:* ]] || KEEP="${KEEP}:latest"
  for m in $(ollama list | awk 'NR > 1 {print $1}'); do
    [[ "$m" == "$KEEP" ]] && continue
    info "Removing model ${m} ..."
    ollama rm "$m" >/dev/null 2>&1
  done
  remove_gpu_libs
  info "Kept only ${KEEP}. Ollama models use $(du -sh /usr/share/ollama 2>/dev/null | cut -f1)."
fi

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
After=network-online.target ollama.service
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
CONF_URL="$(conf_get MINIMAX_BASE_URL)"
info "Model    : $(conf_get MINIMAX_MODEL) at ${CONF_URL}"
if [[ -z "$CONF_MM" && "$CONF_URL" != *127.0.0.1* && "$CONF_URL" != *localhost* ]]; then
  info "NEXT STEP: run the installer again with --local (free, this CPU), --openrouter-key KEY (free cloud) or --minimax-key KEY (paid)."
fi
