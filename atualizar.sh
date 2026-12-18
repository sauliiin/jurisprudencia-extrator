#!/usr/bin/env bash
# Atualiza o acervo: organiza os votos por lei/ato, baixa só o que é novo do Drive, consulta os
# autos citados, mascara o autuado e grava o JSONL público na pasta do site (SITE_DIR). A
# publicação (IA do site, índice da API, commit e push) fica no atualizar_tudo.sh do site.
#
# Uso: SITE_DIR=../jurisprudencia-juntas ./atualizar.sh
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

# As dependências do pipeline ficam no .venv do extrator; sem ele, usa o python3 do ambiente.
if [ -x .venv/bin/python ]; then
  PY=.venv/bin/python
else
  PY=python3
fi

# Login da fonte de autos (SIF_USER, SIF_PASS) no .env, fora do Git.
if [ -f .env ]; then
  set -a
  . ./.env
  set +a
fi
if [ -z "${SIF_USER:-}" ] || [ -z "${SIF_PASS:-}" ]; then
  echo "Defina SIF_USER e SIF_PASS no ambiente ou no arquivo .env." >&2
  exit 1
fi

export SITE_DIR="${SITE_DIR:-../jurisprudencia-juntas}"
if [ ! -d "$SITE_DIR/site_data" ]; then
  echo "SITE_DIR=$SITE_DIR não parece a pasta do site (falta site_data/)." >&2
  exit 1
fi
SITE_DIR="$(cd "$SITE_DIR" && pwd)"

PASTA_PUBLICA_VOTOS="1LW-tLhZfsc8l1-vBFqrFK86rtuUPIDer"

echo "== 1/5 Organizando votos por lei/ato (baixar_e_organizar_por_ato.py) =="
# A cópia organizada por lei/ato é só local; a tarefa agendada pula este passo (ORGANIZAR=0).
if [ "${ORGANIZAR:-1}" = "1" ]; then
  # Erros aqui (ex.: arquivo apagado do Drive) só afetam a cópia local: avisa e segue.
  set +e
  "$PY" -u baixar_e_organizar_por_ato.py --continuar
  status=$?
  set -e
  if [ "$status" -ne 0 ]; then
    echo "[aviso] baixar_e_organizar_por_ato.py terminou com erros (veja acima). Seguindo com o acervo."
  fi
else
  echo "Pulado (ORGANIZAR=0)."
fi

echo
echo "== 2/5 Atualizando acervo público de votos (preparar_acervo_publico.py) =="
"$PY" -u preparar_acervo_publico.py --buscar-novos --workers 8  # 8 = consultas ao SIF em paralelo

echo
echo "== 3/5 Atualizando links públicos do Drive (atualizar_links_drive_publico.py) =="
# Com token_envio.json (escopo drive.file), sobe antes à pasta pública do app o que ainda não tem link.
# Retorna 1 quando sobram arquivos sem link público (sem esse token, ou com falha de envio): eles
# continuam pesquisáveis, só sem o PDF. Não é motivo para abortar a atualização.
set +e
"$PY" -u atualizar_links_drive_publico.py "$PASTA_PUBLICA_VOTOS"
status=$?
set -e
if [ "$status" -ne 0 ]; then
  echo "[aviso] atualizar_links_drive_publico.py terminou com pendências (arquivos sem link público). Seguindo mesmo assim."
fi

echo
echo "== 3b/5 Guardando no Drive o PDF dos autos (atualizar_autos_drive.py) =="
# No site, o número do auto abre o PDF do Drive listado em site_publico/Autos/manifest.json. Sobe o
# PDF dos autos novos (legado ou SIF novo) e acrescenta à lista. O que falhar volta na próxima rodada.
set +e
"$PY" -u atualizar_autos_drive.py
status=$?
set -e
if [ "$status" -ne 0 ]; then
  echo "[aviso] atualizar_autos_drive.py terminou com autos sem PDF no Drive. Seguindo mesmo assim."
fi

echo
echo "== 4/5 Atualizando pareceres (preparar_pareceres.py) =="
"$PY" -u preparar_pareceres.py

echo
echo "== 5/5 Atualizando legislação (preparar_pareceres.py --legislacao) =="
# Texto inteiro, filtro por norma, redação revogada marcada e divisão em artigos.
"$PY" -u preparar_pareceres.py --legislacao

echo
echo "Extrator concluído: JSONL e marco atualizados em $SITE_DIR."
