#!/usr/bin/env bash
# Roda os testes num container descartável da imagem do app, com app/ e tests/
# montados do disco (não precisa rebuild). Sem rede de saída e sem Ollama: os
# testes usam o LLM falso (app/nucleo/llm_falso.py) e a FIPE simulada.
#
#   scripts/testar.sh                    # todos
#   scripts/testar.sh -p 'test_catalogo*.py'   # só um arquivo (padrão do unittest discover)
set -euo pipefail
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
exec docker run --rm --network none \
  -v "$RAIZ/app:/code/app" -v "$RAIZ/tests:/code/tests" \
  -e PYTHONDONTWRITEBYTECODE=1 \
  "${DEV_IMAGEM:-autovale-seminovos-app}" \
  python -m unittest discover -s tests "$@"
