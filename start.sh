#!/usr/bin/env sh
# Asistent HR pe Linux / macOS: ./start.sh
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install --quiet -r requirements.txt
fi
[ -f .env ] || cp .env.example .env
exec .venv/bin/python -m hrapp
