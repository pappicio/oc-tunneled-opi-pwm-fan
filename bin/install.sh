#!/bin/sh
if [ -d /usr/data/opencreator ]; then
    echo "ERROR: this is the printer, and this plugin is for the SBC."
    exit 1
fi
set -e

PLUGIN_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PREP_SCRIPT="$PLUGIN_DIR/bin/pwm_prepare.sh"
SUDOERS_FILE="/etc/sudoers.d/opi-pwm-fan"
TARGET_USER="${SUDO_USER:-$USER}"

# chmod below must not show up as local changes: otherwise the next "git pull" of
# oc-plugin update fails ("local changes would be overwritten")
if [ -d "$PLUGIN_DIR/.git" ] && command -v git >/dev/null 2>&1; then
    git -C "$PLUGIN_DIR" config core.fileMode false || true
fi


if command -v sudo >/dev/null 2>&1 && [ -f "$PREP_SCRIPT" ]; then
    TMP_SUDO="$(mktemp)"
    printf '%s ALL=(root) NOPASSWD: %s\n' "$TARGET_USER" "$PREP_SCRIPT" > "$TMP_SUDO"
    chmod 0440 "$TMP_SUDO"
    if sudo visudo -cf "$TMP_SUDO" >/dev/null 2>&1; then
        sudo cp "$TMP_SUDO" "$SUDOERS_FILE"
        sudo chmod 0440 "$SUDOERS_FILE"
    else
        echo "[WARN] Invalid sudoers syntax, rule not installed." >&2
    fi
    rm -f "$TMP_SUDO"
fi

if [ -x "$PREP_SCRIPT" ] && command -v sudo >/dev/null 2>&1; then
    sudo "$PREP_SCRIPT" || true
elif [ ! -d /sys/class/pwm/pwmchip0/pwm0 ] && [ -w /sys/class/pwm/pwmchip0/export ]; then
    echo 0 > /sys/class/pwm/pwmchip0/export 2>/dev/null || true
fi

if ! command -v gpiomon >/dev/null 2>&1; then
    echo "[INFO] gpiomon missing, installing gpiod for the tachometer..."
    sudo apt-get install -y gpiod >/dev/null 2>&1 || echo "[WARN] Install it manually: sudo apt install gpiod"
fi

OC_PEER_OUT="$(mktemp 2>/dev/null || echo "/tmp/oc-peer.$$")"; export OC_PEER_OUT    # its answers, for the SBC step below
# Other side (SoC / SBC), mDNS, API Server and Mode Monitor: asks, and installs only what is missing. Never fatal.
sh "$PLUGIN_DIR/scripts/oc-peer.sh" sbc "${1:-}" || true
known() { sed -n "s/^$1=//p" "$OC_PEER_OUT" 2>/dev/null || true; }    # answers given to oc-peer.sh

# ---------------------------------------------------------------- Klipper sensor
# [oc_opi_fan OrangePi3W]: temperature, RPM and % in one line. Here oc-plugin links it (see the manifest) and restarts
# Klipper after this script, never during a print. On the Creator the API Server has it.
TARGET_HOME=$(getent passwd "$TARGET_USER" | cut -d: -f6)
[ -n "$TARGET_HOME" ] || TARGET_HOME="$HOME"

echo ""
echo "[INFO] Klipper sensor on the SBC (tunneled)..."
sh "$PLUGIN_DIR/bin/klipper_sensors.sh" "$TARGET_HOME/printer_data/config" || true

echo ""
echo "[INFO] Klipper sensor on the Creator (SoC)..."
CREATOR_IP="$(known HOST)"
CACHE="$TARGET_HOME/printer_data/bridge/data/creator_ip"
[ -z "$CREATOR_IP" ] && [ -f "$CACHE" ] && CREATOR_IP=$(tr -d ' \n' < "$CACHE")
if [ -z "$CREATOR_IP" ] && [ -f "$TARGET_HOME/printer_data/config/config.json" ]; then
    CREATOR_IP=$(sed -n 's/.*"creator_ip"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$TARGET_HOME/printer_data/config/config.json" | head -n1)
fi
# There the sensor comes with the API Server, 1.28.1 or later: nothing of this plugin is installed on the Creator
if [ -z "$CREATOR_IP" ]; then
    echo "[WARN] Creator not found. The sensor there needs its API Server, 1.28.1 or later."
else
    python3 -I - "$CREATOR_IP" <<'EOF' || true
import json, re, sys, urllib.request
host = sys.argv[1]
try:
    with urllib.request.urlopen("http://%s:8765/api/plugins/report" % host, timeout=15) as r:
        there = {p.get("id"): str(p.get("version")) for p in json.load(r)["plugins"]}
except Exception as exc:
    print("[WARN] The API Server of the Creator (%s) does not answer: %s" % (host, exc))
    sys.exit()
if [int(n) for n in re.findall(r"\d+", there.get("api-server", "0"))[:3]] < [1, 28, 1]:
    print("[WARN] The sensor there needs API Server 1.28.1 or later. On the Creator: oc-plugin update api-server")
else:
    print("[INFO] Creator %s: the API Server shows it." % host)
    if "oc-opi-fan-sensor" in there:
        print("[INFO] The small plugin of the versions before is no longer needed. On the Creator: oc-plugin remove oc-opi-fan-sensor")
EOF
fi

rm -f "$OC_PEER_OUT"
echo ""
echo "opi-pwm-fan installation completed."
