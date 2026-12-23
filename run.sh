#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ -n "${PYTHON:-}" ]; then
    exec "$PYTHON" main.py "$@"
fi
for candidate in ".venv/bin/python" ".venv-linux/bin/python"; do
    if [ -x "$candidate" ] && "$candidate" -c "import PySide6, jeepney" >/dev/null 2>&1; then
        exec "$candidate" main.py "$@"
    fi
done
if [ -x ".venv-linux/bin/python" ]; then
    exec ".venv-linux/bin/python" main.py "$@"
fi
if [ -x ".venv/bin/python" ]; then
    exec ".venv/bin/python" main.py "$@"
fi
exec python3 main.py "$@"
