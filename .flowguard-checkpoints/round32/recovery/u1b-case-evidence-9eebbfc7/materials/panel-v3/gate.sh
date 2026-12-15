#!/bin/bash
set -eu
here="$(cd -- "$(dirname -- "$0")" && pwd -P)"
test "$#" -eq 2
exec python3 -E -s -B "$here/panel.py" action "$1" "$2"
