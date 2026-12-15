#!/usr/bin/env bash
set -eu
test "$#" -eq 1
here="$(cd -- "$(dirname -- "$0")" && pwd -P)"
exec python3 -B -I "$here/ledger.py" gate "$1"
