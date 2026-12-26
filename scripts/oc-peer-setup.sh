#!/bin/sh
# Run on the Creator by scripts/oc_setup.py of the API Server, from a copy of this repository, when the SBC asks for it.
[ -d /usr/data/opencreator ] || { echo "ERROR: this is not the Creator"; exit 1; }
sh "$(dirname "$0")/../bin/creator_side.sh" | sh -s
