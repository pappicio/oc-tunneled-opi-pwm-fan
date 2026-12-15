#!/bin/sh
PLUGIN_DIR=${OC_PLUGIN_DIR:-$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)}
exec python3 "$PLUGIN_DIR/bin/fan_daemon.py"
