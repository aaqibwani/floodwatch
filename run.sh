#!/usr/bin/env sh
set -eu
if [ -f .env ]; then
  set -a
  . ./.env
  set +a
fi
exec python3 app.py
