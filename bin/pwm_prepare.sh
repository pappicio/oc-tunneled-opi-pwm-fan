#!/bin/sh
PWM_DEV="/sys/devices/platform/soc@3000000/2527000.pwm"
PWM_CHIP="/sys/class/pwm/pwmchip0"

chmod 0755 /sys/class/pwm "$PWM_DEV" "$PWM_DEV/pwm" 2>/dev/null || true
chgrp -R gpio "$PWM_DEV/pwm/pwmchip0" 2>/dev/null || true
chmod -R g+rwX "$PWM_DEV/pwm/pwmchip0" 2>/dev/null || true

if [ ! -d "$PWM_CHIP/pwm0" ] && [ -w "$PWM_CHIP/export" ]; then
    echo 0 > "$PWM_CHIP/export" 2>/dev/null || true
    sleep 0.2
    chgrp -R gpio "$PWM_DEV/pwm/pwmchip0" 2>/dev/null || true
    chmod -R g+rwX "$PWM_DEV/pwm/pwmchip0" 2>/dev/null || true
fi

# Tachometer: access to /dev/gpiochip* for gpiomon (gpio group)
for c in /dev/gpiochip*; do
    [ -e "$c" ] || continue
    chgrp gpio "$c" 2>/dev/null || true
    chmod 0660 "$c" 2>/dev/null || true
done
exit 0
