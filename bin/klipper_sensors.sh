#!/bin/sh
# klipper_sensors.sh CONFIG_DIR TEMP_PATH RPM_PATH
#
# One-shot and idempotent: prepares Klipper for the Orange Pi sensors.
#   1) creates my-printer.cfg if missing
#   2) adds [include my-printer.cfg] to printer.cfg (before the #*# block) if missing
#   3) adds [temperature_sensor OrangePi3W_mcu] and [temperature_sensor OrangePi3W_fan_rpm] if missing
#   4) backup before every change, restarts Klipper only if something changed
#
# Empty TEMP_PATH = temperature read from the system (Klipper runs on the Orange itself).
# Runs on the SBC (bash/dash) and on the Creator (BusyBox): only sh, grep, awk, cp, mv.
# Klipper cfg files must stay ASCII.

DIR=$1
TEMP_PATH=$2
RPM_PATH=$3
PRINTER="$DIR/printer.cfg"
MY="$DIR/my-printer.cfg"
STAMP=$(date +%Y%m%d-%H%M%S)
CHANGED=0

say() { echo "  [Klipper sensors] $*"; }

[ -f "$PRINTER" ] || { say "ERROR: $PRINTER not found, skipping"; exit 1; }

# safe write: content goes to a temp file in the same folder, then rename
replace_file() { # destination temp_file
    if [ -f "$1" ]; then
        mode=$(stat -c %a "$1" 2>/dev/null || echo 644)
        chmod "$mode" "$2" 2>/dev/null || true
    fi
    sync
    mv -f "$2" "$1"
    sync
}

# 1) my-printer.cfg
if [ ! -f "$MY" ]; then
    printf '# my-printer.cfg: personal settings (updates never touch this file)\n' > "$MY"
    chmod 644 "$MY"
    say "created $MY"
    CHANGED=1
fi

# 2) include in printer.cfg, before the SAVE_CONFIG block (#*#)
if grep -q '^\[include my-printer\.cfg\]' "$PRINTER"; then
    say "include my-printer.cfg already present"
else
    cp -p "$PRINTER" "$PRINTER.bak.opi-fan-$STAMP"
    tmp="$PRINTER.tmp.$$"
    awk 'BEGIN { done = 0 }
         !done && /^#\*#/ { print "[include my-printer.cfg]"; print ""; done = 1 }
         { print }
         END { if (!done) { print ""; print "[include my-printer.cfg]" } }' "$PRINTER" > "$tmp" \
        && replace_file "$PRINTER" "$tmp" || { rm -f "$tmp"; say "ERROR writing $PRINTER"; exit 1; }
    say "added [include my-printer.cfg] to printer.cfg (backup .bak.opi-fan-$STAMP)"
    CHANGED=1
fi

# 3) sensors
NEED_TEMP=1; NEED_RPM=1
grep -q '^\[temperature_sensor OrangePi3W_mcu\]' "$MY" && NEED_TEMP=0
grep -q '^\[temperature_sensor OrangePi3W_fan_rpm\]' "$MY" && NEED_RPM=0

if [ $NEED_TEMP -eq 0 ] && [ $NEED_RPM -eq 0 ]; then
    say "OrangePi3W sensors already present"
else
    cp -p "$MY" "$MY.bak.opi-fan-$STAMP"
    tmp="$MY.tmp.$$"
    cp "$MY" "$tmp"
    {
        echo ""
        echo "# BEGIN opi-pwm-fan (added by the oc-tunneled-opi-pwm-fan plugin)"
        if [ $NEED_TEMP -eq 1 ]; then
            echo "[temperature_sensor OrangePi3W_mcu]"
            echo "sensor_type: temperature_host"
            [ -n "$TEMP_PATH" ] && echo "sensor_path: $TEMP_PATH"
            echo ""
        fi
        if [ $NEED_RPM -eq 1 ]; then
            echo "[temperature_sensor OrangePi3W_fan_rpm]"
            echo "sensor_type: temperature_host"
            echo "sensor_path: $RPM_PATH"
        fi
        echo "# END opi-pwm-fan"
    } >> "$tmp"
    replace_file "$MY" "$tmp"
    [ $NEED_TEMP -eq 1 ] && say "added [temperature_sensor OrangePi3W_mcu]"
    [ $NEED_RPM -eq 1 ] && say "added [temperature_sensor OrangePi3W_fan_rpm]"
    say "backup: my-printer.cfg.bak.opi-fan-$STAMP"
    CHANGED=1
fi

# the file read by the sensors must exist before Klipper starts
for f in "$TEMP_PATH" "$RPM_PATH"; do
    [ -n "$f" ] || continue
    if [ ! -f "$f" ]; then
        mkdir -p "$(dirname "$f")"
        echo "0" > "$f"
        say "created $f (value 0 until data arrives)"
    fi
done

# 4) restart Klipper only if needed and only if Moonraker answers (off on the Creator in tunneled mode)
if [ $CHANGED -eq 1 ]; then
    url="http://127.0.0.1:7125/printer/restart"
    if command -v curl >/dev/null 2>&1 && curl -s -m 5 -X POST "$url" >/dev/null 2>&1; then
        say "Klipper restarted"
    elif [ -x /opt/bin/curl ] && /opt/bin/curl -s -m 5 -X POST "$url" >/dev/null 2>&1; then
        say "Klipper restarted"
    elif command -v wget >/dev/null 2>&1 && wget -q -T 5 -O /dev/null --post-data= "$url" 2>/dev/null; then
        say "Klipper restarted"
    else
        say "Klipper not running here: changes apply at next start"
    fi
else
    say "nothing to do"
fi
exit 0
