#!/bin/sh
# The guide's demo skills (GUIDE.md parts 2 and 3). See scripts/demo_skills.py.
#   ./demo.sh install | check <folder> | fill <folder> [file] | remove [--yes]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
if command -v python3 >/dev/null 2>&1; then py=python3; else py=python; fi
exec "$py" "$here/scripts/demo_skills.py" "$@"
