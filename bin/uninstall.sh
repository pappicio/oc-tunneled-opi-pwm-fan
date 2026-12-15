#!/bin/sh
set -e

SUDOERS_FILE="/etc/sudoers.d/opi-pwm-fan"

if [ -d /sys/class/pwm/pwmchip0/pwm0 ]; then
    echo 0 > /sys/class/pwm/pwmchip0/duty_cycle 2>/dev/null || true
    echo 0 > /sys/class/pwm/pwmchip0/enable 2>/dev/null || true
fi

if command -v sudo >/dev/null 2>&1 && [ -f "$SUDOERS_FILE" ]; then
    sudo rm -f "$SUDOERS_FILE" || true
fi

if command -v systemctl >/dev/null 2>&1; then
    sudo systemctl disable --now opi-pwm-perms.service 2>/dev/null || true
    sudo rm -f /etc/systemd/system/opi-pwm-perms.service
    sudo systemctl reset-failed opi-pwm-perms.service 2>/dev/null || true
    sudo systemctl daemon-reload 2>/dev/null || true
fi

echo "Disinstallazione opi-pwm-fan completata."
