#!/usr/bin/env bash
# Sobe uma cópia do app para desenvolvimento, em paralelo ao app principal (8030).
#
#   scripts/dev_app.sh 8031          # sobe (agente A); 8032 = B, 8033 = C, 8034 = D
#   scripts/dev_app.sh 8031 logs     # acompanha o log (erros de import aparecem aqui)
#   scripts/dev_app.sh 8031 stop     # derruba
#
# - Mesma imagem do compose (autovale-seminovos-app); app/ e tests/ montados do disco,
#   com uvicorn --reload (polling, porque o bind mount do Colima/Docker Desktop no macOS
#   nem sempre entrega eventos de arquivo).
# - Entra na rede do compose e usa o MESMO Ollama (http://ollama:11434): suba antes o
#   stack principal com `docker-compose up -d`.
# - Banco: arquivo PRÓPRIO por porta no mesmo volume (/dados/dev_<PORTA>.sqlite3), para os
#   agentes não pisarem nos dados uns dos outros. Use DEV_BANCO=compartilhado para usar
#   o banco do app principal (/dados/autovale.sqlite3).
# - Porta presa a 127.0.0.1, como no compose.
set -euo pipefail

PORTA="${1:?uso: scripts/dev_app.sh PORTA [up|stop|logs]}"
ACAO="${2:-up}"
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
NOME="trabalho3-dev-${PORTA}"
IMAGEM="${DEV_IMAGEM:-autovale-seminovos-app}"
REDE="${DEV_REDE:-autovale-seminovos_default}"
VOLUME="${DEV_VOLUME_DADOS:-autovale-seminovos_app_dados}"

case "$ACAO" in
  stop) docker rm -f "$NOME" >/dev/null 2>&1 && echo "parado: $NOME" || echo "não estava rodando: $NOME"; exit 0 ;;
  logs) exec docker logs -f "$NOME" ;;
  up) ;;
  *) echo "ação desconhecida: $ACAO (use up|stop|logs)"; exit 2 ;;
esac

if ! docker image inspect "$IMAGEM" >/dev/null 2>&1; then
  echo "imagem $IMAGEM não existe; rode antes: docker-compose build app" >&2; exit 1
fi
if ! docker network inspect "$REDE" >/dev/null 2>&1; then
  echo "rede $REDE não existe; suba antes o stack: docker-compose up -d" >&2; exit 1
fi

if [ "${DEV_BANCO:-proprio}" = "compartilhado" ]; then
  BANCO="/dados/autovale.sqlite3"
else
  BANCO="/dados/dev_${PORTA}.sqlite3"
fi

ENV_ARQ=()
[ -f "$RAIZ/.env" ] && ENV_ARQ=(--env-file "$RAIZ/.env")

docker rm -f "$NOME" >/dev/null 2>&1 || true
docker run -d --name "$NOME" \
  --network "$REDE" \
  -p "127.0.0.1:${PORTA}:8000" \
  -v "$RAIZ/app:/code/app" \
  -v "$RAIZ/tests:/code/tests" \
  -v "$VOLUME:/dados" \
  ${ENV_ARQ[@]+"${ENV_ARQ[@]}"} \
  -e OLLAMA_URL=http://ollama:11434 \
  -e AUTOVALE_DB="$BANCO" \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -e WATCHFILES_FORCE_POLLING=true \
  "$IMAGEM" \
  uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload --reload-dir /code/app >/dev/null

echo "app de desenvolvimento: http://127.0.0.1:${PORTA}  (container $NOME, banco $BANCO)"
echo "log: scripts/dev_app.sh ${PORTA} logs   |   parar: scripts/dev_app.sh ${PORTA} stop"
