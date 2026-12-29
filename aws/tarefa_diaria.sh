#!/usr/bin/env bash
# Tarefa diária (ECS Fargate, agendada pelo EventBridge Scheduler):
#   1. busca os segredos no SSM e o estado do extrator no S3 (bancos e pastas brutas);
#   2. clona o repositório do site e roda o extrator (atualizar.sh), que grava os JSONL e o marco nele;
#   3. baixa o Entendimento e, se o acervo mudou, retreina a IA do site e publica com git push (o
#      deploy do site troca a versão sem tirá-lo do ar); sem nada novo, não há commit nem deploy;
#   4. devolve o estado ao S3. Se algo falhar antes, o estado fica como estava e a próxima rodada refaz.
#
# Se o extrator falhar (SIF ou Drive fora do ar), espera ESPERA_EXTRATOR segundos e tenta de novo, até
# TENTATIVAS_EXTRATOR vezes no total. Senha recusada não se repete, para não bloquear o usuário.
#
# Variáveis: ESTADO_S3 (s3://bucket/prefixo), PARAMETROS_SSM (prefixo dos parâmetros), REPO_SITE
# (dono/repositório), GIT_NOME e GIT_EMAIL (autor dos commits).
# Testes: SEM_PUBLICAR=1 faz o commit sem push e não grava o estado; ESTADO_DIR=/pasta usa uma pasta
# no lugar do S3. SIF_USER/SIF_PASS no ambiente e token.json/credentials.json já presentes em /app
# dispensam o SSM.
# Diagnóstico: `tarefa_diaria.sh verificar` só confere o acesso (tokens do Drive, login no SIF e o PDF
# de um auto já conhecido, ou o de AUTO_TESTE) e sai, sem rodar o extrator nem publicar.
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

# Há o que publicar? O marco ganha data nova a cada rodada e o treino da IA varia um pouco de uma máquina
# para outra: só contam os dados do acervo e o resto do marco (contagens e documentos já vistos). Sem isso,
# toda rodada faria um commit e um deploy do site. Se a comparação falhar, publica (lado seguro).
acervo_mudou() {
  git diff --quiet -- site_data/votos.jsonl site_data/pareceres.jsonl site_data/legislacao.jsonl \
    site_data/entendimento.json site_publico/Autos/manifest.json || return 0
  local resposta
  resposta=$(python3 - <<'EOF'
import json, subprocess

def sem_data(texto):
    return {k: v for k, v in json.loads(texto).items() if k not in ("updated_at", "last_writer")}

antes = subprocess.run(["git", "show", "HEAD:marco_atualizacao.json"], capture_output=True, text=True, check=True)
with open("marco_atualizacao.json", encoding="utf-8") as arquivo:
    print("igual" if sem_data(antes.stdout) == sem_data(arquivo.read()) else "mudou")
EOF
  )
  [ "$resposta" != "igual" ]
}

# O extrator retoma de onde parou, então repetir só refaz o que faltou.
rodar_extrator() {
  local total="${TENTATIVAS_EXTRATOR:-3}" espera="${ESPERA_EXTRATOR:-1800}" tentativa status
  for ((tentativa = 1; ; tentativa++)); do
    status=0
    SITE_DIR="$SITE" ./atualizar.sh || status=$?
    if [ "$status" -eq 0 ]; then return 0; fi
    if [ "$status" -eq 3 ]; then  # SAIDA_ACESSO_RECUSADO, em preparar_acervo_publico.py
      echo "[erro] acesso ao SIF recusado: sem nova tentativa. Confira usuário e senha."
      return "$status"
    fi
    if [ "$tentativa" -ge "$total" ]; then
      echo "[erro] o extrator falhou nas $total tentativas (código $status)."
      return "$status"
    fi
    echo "[aviso] o extrator falhou (código $status); tentativa $((tentativa + 1)) de $total em $((espera / 60)) min."
    sleep "$espera"
  done
}

echo "== Segredos"
if [ -z "${SIF_USER:-}" ]; then SIF_USER="$(parametro sif-usuario)"; fi
if [ -z "${SIF_PASS:-}" ]; then SIF_PASS="$(parametro sif-senha)"; fi
export SIF_USER SIF_PASS
[ -s token.json ] || parametro google-token > token.json
[ -s credentials.json ] || parametro google-credenciais > credentials.json
# Token de escrita para a pasta pública do Drive: opcional (sem ele, decisões novas ficam sem link).
if [ ! -s token_envio.json ] && ! parametro google-token-envio > token_envio.json 2>/dev/null; then
  rm -f token_envio.json
  echo "[aviso] sem $PARAMETROS_SSM/google-token-envio: decisões novas não vão para a pasta pública."
fi
# Sem navegador para autorizar o Drive, sem a cópia local por lei/ato e com a fonte de autos por navegador.
export SEM_INTERACAO=1 ORGANIZAR=0 FONTE_AUTOS="${FONTE_AUTOS:-conectores.sif_navegador}"

if [ "${1:-}" = "verificar" ]; then
  echo "== Verificação de acesso"
  # O auto de teste sai do cache de autos (só leitura); AUTO_TESTE dispensa o banco.
  banco=""
  if [ -z "${AUTO_TESTE:-}" ]; then
    banco="$SEGREDOS/indice_busca.db"
    if [ -n "${ESTADO_S3:-}" ]; then
      aws s3 cp "$ESTADO_S3/indice_busca.db" "$banco" --only-show-errors
    else
      cp "${ESTADO_DIR:?defina ESTADO_S3, ESTADO_DIR ou AUTO_TESTE}/indice_busca.db" "$banco"
    fi
  fi
  python3 - "$banco" <<'EOF'
import os, sqlite3, sys, time
from pathlib import Path

from googleapiclient.discovery import build

import baixar_e_organizar_por_ato as organizador
from fonte_autos import carregar_fonte

falhas = 0
try:
    credenciais = organizador._load_creds(Path("credentials.json"), Path("token.json"))
    drive = build("drive", "v3", credentials=credenciais, cache_discovery=False)
    drive.files().list(pageSize=1, fields="files(id)").execute()
    print("Drive: ok (token renovado)")
except Exception as erro:
    falhas += 1
    print(f"Drive: FALHOU ({type(erro).__name__}: {str(erro)[:300]})")

if Path("token_envio.json").exists():
    from atualizar_links_drive_publico import servico_de_envio

    envio = servico_de_envio(Path("token_envio.json"))
    if envio is None:
        falhas += 1
        print("Drive (envio à pasta pública): FALHOU (token não renovou)")
    else:
        envio.about().get(fields="user(kind)").execute()
        print("Drive (envio à pasta pública): ok (token renovado)")
else:
    print("Drive (envio à pasta pública): sem token, envio desligado")

auto = os.environ.get("AUTO_TESTE")
if not auto:
    with sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True) as banco:
        auto = banco.execute(
            "SELECT numero FROM auto_cache WHERE pdf_encontrado = 1 ORDER BY updated_at DESC LIMIT 1"
        ).fetchone()[0]
fonte = None
try:
    inicio = time.monotonic()
    fonte = carregar_fonte()
    fonte.entrar()
    print(f"SIF: login ok em {time.monotonic() - inicio:.1f} s")
    pdf = fonte.pdf_do_auto(auto)
    if pdf and pdf.startswith(b"%PDF"):
        print(f"SIF: PDF do auto de teste com {len(pdf)} bytes")
    else:
        falhas += 1
        print("SIF: FALHOU (o auto de teste, que já teve PDF, voltou sem PDF)")
except Exception as erro:
    falhas += 1
    print(f"SIF: FALHOU ({type(erro).__name__}: {str(erro)[:300]})")
finally:
    if hasattr(fonte, "fechar"):
        fonte.fechar()

print("Verificação concluída." if not falhas else f"Verificação com {falhas} falha(s).")
sys.exit(1 if falhas else 0)
EOF
  exit 0
fi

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
rodar_extrator

echo "== Entendimento das Juntas"
cd "$SITE"
if ! python3 -u -m api.entendimento; then
  echo "[aviso] Entendimento não baixado; mantendo o anterior."
fi

if ! acervo_mudou; then
  echo "== Publicação"
  echo "Nada novo para publicar."
else
  echo "== IA do site"
  if ! python3 -u treinar_ia.py; then
    echo "[aviso] treinar_ia.py falhou; mantendo o modelo anterior."
    git checkout -- site_data/ia
  fi

  echo "== Publicação"
  git add site_data/votos.jsonl site_data/pareceres.jsonl site_data/legislacao.jsonl site_data/entendimento.json \
    marco_atualizacao.json site_data/ia site_publico/Autos/manifest.json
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
