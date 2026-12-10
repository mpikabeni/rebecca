#!/bin/sh
set -eu
: "${TELEGRAM_API_ID:?variable manquante}" "${TELEGRAM_API_HASH:?variable manquante}"
mkdir -p /tmp/api/temp
# Serveur local accessible uniquement depuis le conteneur, relancé s'il s'arrête
(while true; do
  telegram-bot-api --local --http-ip-address=127.0.0.1 --http-port=8081 \
    --dir=/tmp/api --temp-dir=/tmp/api/temp || true
  sleep 5
done) &
until nc -z 127.0.0.1 8081; do sleep 1; done
export TELEGRAM_API_URL=http://127.0.0.1:8081
exec /venv/bin/python run.py
