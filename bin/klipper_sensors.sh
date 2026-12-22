#!/bin/sh
# klipper_sensors.sh CONFIG_DIR TEMP_PATH RPM_PATH
#
# Una tantum e idempotente: prepara Klipper per i sensori dell'Orange Pi.
#   1) crea my-printer.cfg se manca
#   2) aggiunge [include my-printer.cfg] in printer.cfg (prima del blocco #*#) se manca
#   3) aggiunge [temperature_sensor OrangePi3W_mcu] e [temperature_sensor OrangePi3W_fan_rpm] se mancano
#   4) backup prima di ogni modifica, riavvio di Klipper solo se ha cambiato qualcosa
#
# TEMP_PATH vuoto = temperatura letta dal sistema (Klipper gira sull'Orange stesso).
# Gira sia sull'SBC (bash/dash) sia sulla Creator (BusyBox): solo sh, grep, awk, cp, mv.
# I cfg di Klipper devono restare ASCII.

DIR=$1
TEMP_PATH=$2
RPM_PATH=$3
PRINTER="$DIR/printer.cfg"
MY="$DIR/my-printer.cfg"
STAMP=$(date +%Y%m%d-%H%M%S)
CHANGED=0

say() { echo "  [sensori Klipper] $*"; }

[ -f "$PRINTER" ] || { say "ERRORE: $PRINTER non trovato, salto"; exit 1; }

# scrittura sicura: contenuto in un file temporaneo nella stessa cartella, poi rename
replace_file() { # destinazione file_temporaneo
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
    printf '# my-printer.cfg: impostazioni personali (gli aggiornamenti non lo toccano)\n' > "$MY"
    chmod 644 "$MY"
    say "creato $MY"
    CHANGED=1
fi

# 2) include in printer.cfg, prima del blocco SAVE_CONFIG (#*#)
if grep -q '^\[include my-printer\.cfg\]' "$PRINTER"; then
    say "include my-printer.cfg gia' presente"
else
    cp -p "$PRINTER" "$PRINTER.bak.opi-fan-$STAMP"
    tmp="$PRINTER.tmp.$$"
    awk 'BEGIN { done = 0 }
         !done && /^#\*#/ { print "[include my-printer.cfg]"; print ""; done = 1 }
         { print }
         END { if (!done) { print ""; print "[include my-printer.cfg]" } }' "$PRINTER" > "$tmp" \
        && replace_file "$PRINTER" "$tmp" || { rm -f "$tmp"; say "ERRORE scrivendo $PRINTER"; exit 1; }
    say "aggiunto [include my-printer.cfg] in printer.cfg (backup .bak.opi-fan-$STAMP)"
    CHANGED=1
fi

# 3) sensori
NEED_TEMP=1; NEED_RPM=1
grep -q '^\[temperature_sensor OrangePi3W_mcu\]' "$MY" && NEED_TEMP=0
grep -q '^\[temperature_sensor OrangePi3W_fan_rpm\]' "$MY" && NEED_RPM=0

if [ $NEED_TEMP -eq 0 ] && [ $NEED_RPM -eq 0 ]; then
    say "sensori OrangePi3W gia' presenti"
else
    cp -p "$MY" "$MY.bak.opi-fan-$STAMP"
    tmp="$MY.tmp.$$"
    cp "$MY" "$tmp"
    {
        echo ""
        echo "# BEGIN opi-pwm-fan (aggiunto dal plugin oc-tunneled-opi-pwm-fan)"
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
    [ $NEED_TEMP -eq 1 ] && say "aggiunto [temperature_sensor OrangePi3W_mcu]"
    [ $NEED_RPM -eq 1 ] && say "aggiunto [temperature_sensor OrangePi3W_fan_rpm]"
    say "backup: my-printer.cfg.bak.opi-fan-$STAMP"
    CHANGED=1
fi

# il file letto dai sensori deve esistere prima che Klipper parta
for f in "$TEMP_PATH" "$RPM_PATH"; do
    [ -n "$f" ] || continue
    if [ ! -f "$f" ]; then
        mkdir -p "$(dirname "$f")"
        echo "0" > "$f"
        say "creato $f (valore 0 finche' non arrivano dati)"
    fi
done

# 4) riavvio Klipper solo se serve e solo se Moonraker risponde (in tunneled sulla Creator e' spento)
if [ $CHANGED -eq 1 ]; then
    url="http://127.0.0.1:7125/printer/restart"
    if command -v curl >/dev/null 2>&1 && curl -s -m 5 -X POST "$url" >/dev/null 2>&1; then
        say "Klipper riavviato"
    elif [ -x /opt/bin/curl ] && /opt/bin/curl -s -m 5 -X POST "$url" >/dev/null 2>&1; then
        say "Klipper riavviato"
    elif command -v wget >/dev/null 2>&1 && wget -q -T 5 -O /dev/null --post-data= "$url" 2>/dev/null; then
        say "Klipper riavviato"
    else
        say "Klipper non attivo qui: le modifiche valgono al prossimo avvio"
    fi
else
    say "niente da fare"
fi
exit 0
