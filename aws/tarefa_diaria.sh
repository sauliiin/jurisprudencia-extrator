#!/usr/bin/env bash
# Tarefa diária (ECS Fargate, agendada pelo EventBridge Scheduler):
#   1. busca os segredos no SSM e o estado do extrator no S3 (bancos e pastas brutas);
#   2. clona o repositório do site e roda o extrator (atualizar.sh), que grava os JSONL e o marco nele;
#   3. baixa o Entendimento, retreina a IA do site e publica com git push (o deploy do site troca a
#      versão sem tirá-lo do ar);
#   4. devolve o estado ao S3. Se algo falhar antes, o estado fica como estava e a próxima rodada refaz.
#
# Variáveis: ESTADO_S3 (s3://bucket/prefixo), PARAMETROS_SSM (prefixo dos parâmetros), REPO_SITE
# (dono/repositório), GIT_NOME e GIT_EMAIL (autor dos commits).
# Testes: SEM_PUBLICAR=1 faz o commit sem push e não grava o estado; ESTADO_DIR=/pasta usa uma pasta
# no lugar do S3. SIF_USER/SIF_PASS no ambiente e token.json/credentials.json já presentes em /app
# dispensam o SSM.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
APP="$(pwd)"

: "${REPO_SITE:=sauliiin/jurisprudencia-juntas}"
: "${PARAMETROS_SSM:=/omniailab/extrator}"
: "${GIT_NOME:?defina GIT_NOME (autor dos commits)}"
: "${GIT_EMAIL:?defina GIT_EMAIL (autor dos commits)}"
SITE=/tmp/site
SEGREDOS="$(mktemp -d)"
trap 'rm -rf "$SEGREDOS"' EXIT
umask 077

# Bancos e pastas brutas do extrator (o .db-wal/.db-shm vai junto se existir).
INCLUIR=(--exclude "*" --include "pipeline_cache.db*" --include "indice_busca.db*"
  --include "votos_brutos/*" --include "pareceres_brutos/*" --include "legislacao_brutos/*")

parametro() {
  aws ssm get-parameter --with-decryption --name "$PARAMETROS_SSM/$1" --query Parameter.Value --output text
}

echo "== Segredos"
if [ -z "${SIF_USER:-}" ]; then SIF_USER="$(parametro sif-usuario)"; fi
if [ -z "${SIF_PASS:-}" ]; then SIF_PASS="$(parametro sif-senha)"; fi
export SIF_USER SIF_PASS
[ -s token.json ] || parametro google-token > token.json
[ -s credentials.json ] || parametro google-credenciais > credentials.json
# Sem navegador para autorizar o Drive, sem a cópia local por lei/ato e com a fonte de autos por navegador.
export SEM_INTERACAO=1 ORGANIZAR=0 FONTE_AUTOS="${FONTE_AUTOS:-conectores.sif_navegador}"

echo "== Estado do extrator"
if [ -n "${ESTADO_S3:-}" ]; then
  aws s3 sync "$ESTADO_S3/" . --only-show-errors "${INCLUIR[@]}"
elif [ -n "${ESTADO_DIR:-}" ]; then
  for item in pipeline_cache.db indice_busca.db votos_brutos pareceres_brutos legislacao_brutos; do
    [ -e "$ESTADO_DIR/$item" ] && cp -a "$ESTADO_DIR/$item" .
  done
else
  echo "Defina ESTADO_S3 ou ESTADO_DIR." >&2
  exit 1
fi
ls -d pipeline_cache.db indice_busca.db votos_brutos 2>/dev/null | sed 's/^/  /'

echo "== Repositório do site ($REPO_SITE)"
rm -rf "$SITE"
git clone -q --depth 1 "https://github.com/$REPO_SITE.git" "$SITE"

echo "== Extrator"
SITE_DIR="$SITE" ./atualizar.sh

echo "== Entendimento das Juntas"
cd "$SITE"
if ! python3 -u -m api.entendimento; then
  echo "[aviso] Entendimento não baixado; mantendo o anterior."
fi

echo "== IA do site"
if ! python3 -u treinar_ia.py; then
  echo "[aviso] treinar_ia.py falhou; mantendo o modelo anterior."
  git checkout -- site_data/ia
fi

echo "== Publicação"
git add site_data/votos.jsonl site_data/pareceres.jsonl site_data/legislacao.jsonl site_data/entendimento.json \
  marco_atualizacao.json site_data/ia
if git diff --cached --quiet; then
  echo "Nada novo para publicar."
else
  git -c user.name="$GIT_NOME" -c user.email="$GIT_EMAIL" commit -q \
    -m "Atualiza acervo público: votos, pareceres, legislação e Entendimento ($(date '+%Y-%m-%d %H:%M'))"
  git show --stat --format='%h %s' HEAD | tail -n 8
  if [ "${SEM_PUBLICAR:-0}" = "1" ]; then
    echo "SEM_PUBLICAR=1: commit só no contêiner, sem push."
  else
    parametro github-chave > "$SEGREDOS/github"
    export GIT_SSH_COMMAND="ssh -i $SEGREDOS/github -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes"
    destino="git@github.com:$REPO_SITE.git"
    if ! git push -q "$destino" HEAD:main; then
      # Alguém publicou no meio da rodada: aplica o commit por cima e tenta de novo uma vez.
      git fetch -q --depth 50 "$destino" main
      git -c user.name="$GIT_NOME" -c user.email="$GIT_EMAIL" rebase -q FETCH_HEAD
      git push -q "$destino" HEAD:main
    fi
    echo "Publicado: o deploy do site começa agora."
  fi
fi

echo "== Guardando o estado"
cd "$APP"
if [ "${SEM_PUBLICAR:-0}" = "1" ]; then
  echo "SEM_PUBLICAR=1: estado não gravado."
elif [ -n "${ESTADO_S3:-}" ]; then
  aws s3 sync . "$ESTADO_S3/" --only-show-errors --delete "${INCLUIR[@]}"
else
  for item in pipeline_cache.db indice_busca.db votos_brutos pareceres_brutos legislacao_brutos; do
    [ -e "$item" ] && rm -rf "${ESTADO_DIR:?}/$item" && cp -a "$item" "$ESTADO_DIR/"
  done
fi

python3 - "$SITE/marco_atualizacao.json" <<'EOF'
import json, sys
contagens = json.load(open(sys.argv[1])).get("counts", {})
print("Acervo:", contagens.get("jsonl_registros"), "decisões |", contagens.get("autos"), "autos |",
      contagens.get("pulados"), "documentos pulados")
EOF
echo "Tarefa concluída."
