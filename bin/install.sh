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
# Klipper after this script, never during a print. On the Creator it is a small plugin, oc-opi-fan-sensor, sent over SSH.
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
# The API Server of the Creator lists its plugins: same version there, nothing to do and no password to ask
up_to_date() {
    [ -n "$CREATOR_IP" ] && python3 -I - "$CREATOR_IP" "$PLUGIN_DIR/creator/opencreator-plugin.json" 2>/dev/null <<'EOF'
import json, sys, urllib.request
want = json.load(open(sys.argv[2]))
with urllib.request.urlopen("http://%s:8765/api/plugins" % sys.argv[1], timeout=8) as r:
    there = {p.get("id"): p.get("version") for p in json.load(r)["plugins"]}
sys.exit(there.get(want["id"]) != want["version"])
EOF
}
# Questions go straight to the terminal: oc-plugin collects the script's normal
# output and shows it only at the end, so a printf on stdout would not be visible.
ask() { # text default -> answer in $REPLY
    printf "%s [%s]: " "$1" "$2" > /dev/tty
    read -r REPLY < /dev/tty || REPLY=""
    [ -n "$REPLY" ] || REPLY="$2"
}
# Linked (oc-plugin link): the API Server of the Creator installs it, no SSH and no password
SETUP="$(dirname "$PLUGIN_DIR")/oc-tunneled-mode-monitor/scripts/oc_setup.py"
by_link() {
    [ -n "$CREATOR_IP" ] && [ -f "$SETUP" ] && python3 -I "$SETUP" check 2>/dev/null || return 1
    REF="$(git -C "$PLUGIN_DIR" rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
    case "$REF" in main|HEAD) REF="" ;; esac
    echo "[INFO] Creator $CREATOR_IP: installing, without SSH..."
    python3 -I "$SETUP" install oc-tunneled-opi-pwm-fan ${REF:+--ref "$REF"}
}
if up_to_date; then
    echo "[INFO] Creator $CREATOR_IP: already up to date."
elif by_link; then
    echo "[INFO] Creator: done."
elif ! { : > /dev/tty; } 2>/dev/null; then
    echo "[WARN] No terminal for the SSH questions: Creator skipped. From an SSH terminal: sh $PLUGIN_DIR/bin/install.sh"
else
    echo "" > /dev/tty
    echo "=== Orange Pi sensor on the Creator (SoC), via SSH ===" > /dev/tty
    [ -n "$CREATOR_IP" ] && echo "Creator found: $CREATOR_IP" > /dev/tty
    ask "Set up the Creator too?" "Y/n"
    case "$REPLY" in
        n|N|no|NO|No) echo "[INFO] Creator skipped." | tee /dev/tty;;
        *)
            [ -n "$(known HOST)" ] || { ask "Creator IP" "${CREATOR_IP:-opencreatorsoc.local}"; CREATOR_IP=$REPLY; }
            SSH_USER="$(known USER)"; [ -n "$SSH_USER" ] || { ask "SSH user" "opencreator"; SSH_USER=$REPLY; }
            SSH_PORT="$(known PORT)"; [ -n "$SSH_PORT" ] || { ask "SSH port" "22"; SSH_PORT=$REPLY; }
            echo "ssh will now ask for the password of $SSH_USER@$CREATOR_IP (only once)." > /dev/tty
            if sh "$PLUGIN_DIR/bin/creator_side.sh" | ssh -p "$SSH_PORT" -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new \
                   -l "$SSH_USER" "$CREATOR_IP" sh -s > /dev/tty 2>&1; then
                echo "[INFO] Creator: done." | tee /dev/tty
            else
                echo "[WARN] Creator not set up (see above). To try again: sh $PLUGIN_DIR/bin/install.sh" | tee /dev/tty
            fi;;
    esac
fi

rm -f "$OC_PEER_OUT"
echo ""
echo "opi-pwm-fan installation completed."
