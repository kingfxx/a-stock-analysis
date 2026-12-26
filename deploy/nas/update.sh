#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"
exec python3 -I -c 'import sys; sys.path.insert(0, "."); from tools.synology import main; main()' "$@"
