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

echo "Installazione opi-pwm-fan completata."
