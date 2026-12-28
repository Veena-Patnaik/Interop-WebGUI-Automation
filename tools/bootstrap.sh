#!/usr/bin/env sh
# Set up the suite on Linux or macOS.
#   sh tools/bootstrap.sh            # online
#   sh tools/bootstrap.sh --offline  # install from ./wheelhouse
set -e
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3,8) else 1)' || {
  echo "Python 3.8+ required; found $($PY -V 2>&1)"; exit 1; }

[ -d .venv ] || "$PY" -m venv .venv
. .venv/bin/activate

if [ "$1" = "--offline" ]; then
  pip install --no-index --find-links=wheelhouse -r requirements.txt
else
  pip install -r requirements.txt
fi

[ -f config/secrets.yaml ] || cp config/secrets.example.yaml config/secrets.yaml
echo "Ready. Edit config/secrets.yaml, then:"
echo "  python run_sanity.py preflight --lab vizag"
