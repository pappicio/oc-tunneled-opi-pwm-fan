#!/bin/sh
# Prints the script that install.sh sends to the Creator over SSH. There it removes the old sensors from my-printer.cfg
# and installs the small oc-opi-fan-sensor plugin, so that oc-plugin keeps module and section together.
DIR="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
put() { printf "cat > \"\$D/%s\" <<'OC_END'\n" "$2"; cat "$DIR/$1"; printf '\nOC_END\n'; }
cat <<'EOS'
export OC_NO_PEER=1 PATH="$PATH:/opt/bin:/opt/sbin"
R=/usr/data/opencreator; P=$R/plugins/oc-opi-fan-sensor; OCP=$R/plugin-manager/oc-plugin; C=$R/klipper/config
[ -f "$OCP" ] || { echo "ERROR: oc-plugin not found, is this the Creator 5?"; exit 1; }
D="$(mktemp -d)" || exit 1
trap 'rm -rf "$D"' EXIT
EOS
put creator/opencreator-plugin.json opencreator-plugin.json
put klippy/oc_opi_fan.py oc_opi_fan.py
put klippy/opi-fan.cfg opi-fan.cfg
put bin/klipper_sensors.sh clean.sh
cat <<'EOS'
[ ! -f "$C/my-printer.cfg" ] || cp -p "$C/my-printer.cfg" "$D/before"
sh "$D/clean.sh" "$C" || exit 1
rm -f "$D/clean.sh"
same=1
for f in opencreator-plugin.json oc_opi_fan.py opi-fan.cfg; do cmp -s "$D/$f" "$P/$f" || same=0; done
if [ $same = 1 ]; then echo "oc-opi-fan-sensor already up to date"; exit 0; fi
mkdir "$D/oc-opi-fan-sensor" && mv "$D/opencreator-plugin.json" "$D/oc_opi_fan.py" "$D/opi-fan.cfg" "$D/oc-opi-fan-sensor/"
[ ! -d "$P" ] || sh "$OCP" remove oc-opi-fan-sensor --no-restart
if ! sh "$OCP" install "$D/oc-opi-fan-sensor"; then
    [ ! -f "$D/before" ] || cp -p "$D/before" "$C/my-printer.cfg"
    echo "ERROR: oc-opi-fan-sensor not installed, my-printer.cfg put back as it was"
    exit 1
fi
EOS
