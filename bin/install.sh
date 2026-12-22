#!/bin/sh
set -e

PLUGIN_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PREP_SCRIPT="$PLUGIN_DIR/bin/pwm_prepare.sh"
SUDOERS_FILE="/etc/sudoers.d/opi-pwm-fan"
TARGET_USER="${SUDO_USER:-$USER}"

chmod +x "$PLUGIN_DIR/bin/fan_daemon.py"
if [ -f "$PREP_SCRIPT" ]; then
    chmod +x "$PREP_SCRIPT"
fi

if command -v sudo >/dev/null 2>&1 && [ -f "$PREP_SCRIPT" ]; then
    TMP_SUDO="$(mktemp)"
    printf '%s ALL=(root) NOPASSWD: %s\n' "$TARGET_USER" "$PREP_SCRIPT" > "$TMP_SUDO"
    chmod 0440 "$TMP_SUDO"
    if visudo -cf "$TMP_SUDO" >/dev/null 2>&1; then
        sudo cp "$TMP_SUDO" "$SUDOERS_FILE"
        sudo chmod 0440 "$SUDOERS_FILE"
    else
        echo "[WARN] Sintassi sudoers non valida, regola non installata." >&2
    fi
    rm -f "$TMP_SUDO"
fi

if [ -x "$PREP_SCRIPT" ] && command -v sudo >/dev/null 2>&1; then
    sudo "$PREP_SCRIPT" || true
elif [ ! -d /sys/class/pwm/pwmchip0/pwm0 ] && [ -w /sys/class/pwm/pwmchip0/export ]; then
    echo 0 > /sys/class/pwm/pwmchip0/export 2>/dev/null || true
fi

if ! command -v gpiomon >/dev/null 2>&1; then
    echo "[INFO] gpiomon mancante, installo gpiod per il contagiri..."
    sudo apt-get install -y gpiod >/dev/null 2>&1 || echo "[WARN] Installa a mano: sudo apt install gpiod"
fi

# ---------------------------------------------------------------- sensori in Klipper
# Una tantum e idempotente, su SBC (locale) e Creator (SSH): my-printer.cfg, include,
# [temperature_sensor OrangePi3W_mcu] e [temperature_sensor OrangePi3W_fan_rpm].
SENSORS="$PLUGIN_DIR/bin/klipper_sensors.sh"
chmod +x "$SENSORS"
TARGET_HOME=$(getent passwd "$TARGET_USER" | cut -d: -f6)
[ -n "$TARGET_HOME" ] || TARGET_HOME="$HOME"

echo ""
echo "[INFO] Sensori Klipper sull'SBC (tunneled)..."
if [ "$(id -un)" = "$TARGET_USER" ]; then
    sh "$SENSORS" "$TARGET_HOME/printer_data/config" "" "$TARGET_HOME/printer_data/bridge/data/sbc_fan_rpm" || true
else
    sudo -u "$TARGET_USER" sh "$SENSORS" "$TARGET_HOME/printer_data/config" "" "$TARGET_HOME/printer_data/bridge/data/sbc_fan_rpm" || true
fi

echo ""
echo "[INFO] Sensori Klipper sulla Creator (SoC), via SSH..."
CREATOR_IP=""
CACHE="$TARGET_HOME/printer_data/bridge/data/creator_ip"
[ -f "$CACHE" ] && CREATOR_IP=$(tr -d ' \n' < "$CACHE")
if [ -z "$CREATOR_IP" ] && [ -f "$TARGET_HOME/printer_data/config/config.json" ]; then
    CREATOR_IP=$(sed -n 's/.*"creator_ip"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$TARGET_HOME/printer_data/config/config.json" | head -n1)
fi
if [ -z "$CREATOR_IP" ]; then
    echo "[WARN] IP della Creator sconosciuto (serve oc-tunneled-mode-monitor): salto la Creator."
elif [ ! -t 0 ] && [ ! -r /dev/tty ]; then
    echo "[WARN] Nessun terminale per la password SSH: salto la Creator (rifai install/update da terminale)."
else
    printf "Configuro i sensori anche sulla Creator %s via SSH? [S/n] " "$CREATOR_IP"
    read -r ans < /dev/tty || ans=n
    case "$ans" in
        n|N|no|NO) echo "[INFO] Creator saltata.";;
        *)
            printf "Utente SSH Creator [opencreator]: "; read -r SSH_USER < /dev/tty || SSH_USER=""
            printf "Porta SSH Creator [22]: "; read -r SSH_PORT < /dev/tty || SSH_PORT=""
            SSH_USER=${SSH_USER:-opencreator}; SSH_PORT=${SSH_PORT:-22}
            BD=/usr/data/opencreator/bridge/data
            if ssh -p "$SSH_PORT" -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new \
                   "$SSH_USER@$CREATOR_IP" sh -s -- /usr/data/opencreator/klipper/config "$BD/sbc_temp" "$BD/sbc_fan_rpm" < "$SENSORS"; then
                echo "[INFO] Creator: fatto."
            else
                echo "[WARN] Creator: SSH non riuscito, sensori non configurati (rifai l'update quando la Creator risponde)."
            fi;;
    esac
fi

echo ""
echo "Installazione opi-pwm-fan completata."
