#!/bin/sh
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

chmod +x "$PLUGIN_DIR/bin/fan_daemon.py"
if [ -f "$PREP_SCRIPT" ]; then
    chmod +x "$PREP_SCRIPT"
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

# ---------------------------------------------------------------- Klipper sensors
# One-shot and idempotent, on the SBC (local) and the Creator (SSH): my-printer.cfg, include,
# [temperature_sensor OrangePi3W_mcu] and [temperature_sensor OrangePi3W_fan_rpm].
SENSORS="$PLUGIN_DIR/bin/klipper_sensors.sh"
chmod +x "$SENSORS"
TARGET_HOME=$(getent passwd "$TARGET_USER" | cut -d: -f6)
[ -n "$TARGET_HOME" ] || TARGET_HOME="$HOME"

echo ""
echo "[INFO] Klipper sensors on the SBC (tunneled)..."
{ : > /dev/tty; } 2>/dev/null && OUT=/dev/tty || OUT=/dev/null
if [ "$(id -un)" = "$TARGET_USER" ]; then
    sh "$SENSORS" "$TARGET_HOME/printer_data/config" "" "$TARGET_HOME/printer_data/bridge/data/sbc_fan_rpm" 2>&1 | tee -a "$OUT" || true
else
    sudo -u "$TARGET_USER" sh "$SENSORS" "$TARGET_HOME/printer_data/config" "" "$TARGET_HOME/printer_data/bridge/data/sbc_fan_rpm" 2>&1 | tee -a "$OUT" || true
fi

echo ""
echo "[INFO] Klipper sensors on the Creator (SoC), via SSH..."
CREATOR_IP="$(known HOST)"
CACHE="$TARGET_HOME/printer_data/bridge/data/creator_ip"
[ -z "$CREATOR_IP" ] && [ -f "$CACHE" ] && CREATOR_IP=$(tr -d ' \n' < "$CACHE")
if [ -z "$CREATOR_IP" ] && [ -f "$TARGET_HOME/printer_data/config/config.json" ]; then
    CREATOR_IP=$(sed -n 's/.*"creator_ip"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$TARGET_HOME/printer_data/config/config.json" | head -n1)
fi
# Questions go straight to the terminal: oc-plugin collects the script's normal
# output and shows it only at the end, so a printf on stdout would not be visible.
ask() { # text default -> answer in $REPLY
    printf "%s [%s]: " "$1" "$2" > /dev/tty
    read -r REPLY < /dev/tty || REPLY=""
    [ -n "$REPLY" ] || REPLY="$2"
}
if ! { : > /dev/tty; } 2>/dev/null; then
    echo "[WARN] No terminal for the SSH questions: skipping the Creator (run the update again from a terminal)."
else
    echo "" > /dev/tty
    echo "=== Klipper sensors on the Creator (SoC), via SSH ===" > /dev/tty
    [ -n "$CREATOR_IP" ] && echo "Creator IP found: $CREATOR_IP" > /dev/tty
    ask "Set up the Creator too? (y/n)" "y"
    case "$REPLY" in
        n|N|no|NO) echo "[INFO] Creator skipped." | tee /dev/tty;;
        *)
            [ -n "$(known HOST)" ] || { ask "Creator IP" "${CREATOR_IP:-192.168.1.194}"; CREATOR_IP=$REPLY; }
            SSH_USER="$(known USER)"; [ -n "$SSH_USER" ] || { ask "SSH user" "opencreator"; SSH_USER=$REPLY; }
            SSH_PORT="$(known PORT)"; [ -n "$SSH_PORT" ] || { ask "SSH port" "22"; SSH_PORT=$REPLY; }
            echo "ssh will now ask for the password of $SSH_USER@$CREATOR_IP (only once)." > /dev/tty
            BD=/usr/data/opencreator/bridge/data
            if ssh -p "$SSH_PORT" -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new \
                   "$SSH_USER@$CREATOR_IP" sh -s -- /usr/data/opencreator/klipper/config "$BD/sbc_temp" "$BD/sbc_fan_rpm" < "$SENSORS" > /dev/tty 2>&1; then
                echo "[INFO] Creator: done." | tee /dev/tty
            else
                echo "[WARN] Creator: SSH failed, sensors not configured (run the update again)." | tee /dev/tty
            fi;;
    esac
fi

rm -f "$OC_PEER_OUT"
echo ""
echo "opi-pwm-fan installation completed."
