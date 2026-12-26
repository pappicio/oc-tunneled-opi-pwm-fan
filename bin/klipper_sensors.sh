#!/bin/sh
# klipper_sensors.sh CONFIG_DIR
#
# Removes from my-printer.cfg the two sensors of the versions before 1.7.0, replaced by [oc_opi_fan OrangePi3W]:
#   [temperature_sensor OrangePi3W_mcu] and [temperature_sensor OrangePi3W_fan_rpm] (RPM shown as degrees)
# Everything else in the file stays as it is. Backup before the change. Nothing to do: nothing is written.
# Runs on the SBC (dash) and on the Creator (BusyBox).

MY="$1/my-printer.cfg"
say() { echo "  [Klipper sensors] $*"; }

[ ! -L "$MY" ] || MY="$(readlink -f "$MY")"
if ! grep -Eq '^\[temperature_sensor +OrangePi3W_(mcu|fan_rpm)\]|^# (BEGIN|END) opi-pwm-fan' "$MY" 2>/dev/null; then
    say "no old OrangePi3W sensors in my-printer.cfg"
    exit 0
fi
BAK="$MY.bak.opi-fan-$(date +%Y%m%d-%H%M%S)"
TMP="$MY.tmp.$$"
cp -p "$MY" "$BAK" && cp -p "$MY" "$TMP" || { rm -f "$TMP"; say "ERROR: cannot write next to $MY"; exit 1; }
# in an old section: options go, comments are kept only if no other option of that section follows them
if awk '
    /^# (BEGIN|END) opi-pwm-fan/ { next }
    /^\[/ {
        if (old) printf "%s", held
        held = ""
        old = ($0 ~ /^\[temperature_sensor +OrangePi3W_(mcu|fan_rpm)\]/)
        if (old) next
    }
    old && /^[ \t]*[#;]/ { held = held $0 "\n"; next }
    old { if ($0 !~ /^[ \t\r]*$/) held = ""; next }
    { print }
    END { if (old) printf "%s", held }
' "$MY" > "$TMP" && sync && mv -f "$TMP" "$MY"; then
    sync
    say "removed the old OrangePi3W sensors from my-printer.cfg (backup: $(basename "$BAK"))"
else
    rm -f "$TMP"
    say "ERROR writing $MY"
    exit 1
fi
OTHER="$(grep -lE '^\[temperature_sensor +OrangePi3W_(mcu|fan_rpm)\]' "$1"/*.cfg 2>/dev/null | tr '\n' ' ')"
[ -z "$OTHER" ] || say "WARNING: they are also in: $OTHER - remove them by hand"
exit 0
