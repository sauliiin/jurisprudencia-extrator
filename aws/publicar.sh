#!/usr/bin/env bash
# Publica a tarefa diária na AWS, a partir do computador (precisa do `aws login` e do Docker).
#
#   aws/publicar.sh infra      cria/atualiza a pilha (ECR, S3, ECS, agenda, alerta)
#   aws/publicar.sh imagem     monta a imagem e envia ao ECR
#   aws/publicar.sh segredos   grava no SSM o login do SIF, os tokens do Google e a chave de push
#   aws/publicar.sh estado     envia os bancos e as pastas brutas locais ao S3 (primeira vez)
#   aws/publicar.sh rodar      roda a tarefa agora e espera ela terminar
#   aws/publicar.sh rodar verificar   só confere o acesso ao Drive e ao SIF, a partir da AWS
#   SEM_PUBLICAR=1 aws/publicar.sh rodar   rodada completa, sem push e sem gravar o estado
#
# Variáveis: AWS_REGION (padrão sa-east-1), PREFIXO (omniailab-extrator), GIT_NOME, GIT_EMAIL,
# EMAIL_ALERTA (opcional), REPO_SITE (sauliiin/jurisprudencia-juntas).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

export AWS_REGION="${AWS_REGION:-sa-east-1}"
PREFIXO="${PREFIXO:-omniailab-extrator}"
PILHA="$PREFIXO"
REPO_SITE="${REPO_SITE:-sauliiin/jurisprudencia-juntas}"
SSM="/omniailab/extrator"

saida() {
  aws cloudformation describe-stacks --stack-name "$PILHA" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}

infra() {
  : "${GIT_NOME:?defina GIT_NOME}" "${GIT_EMAIL:?defina GIT_EMAIL}"
  local vpc subredes
  vpc=$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)
  subredes=$(aws ec2 describe-subnets --filters Name=default-for-az,Values=true \
    --query 'Subnets[].SubnetId' --output text | tr '\t' ',')
  aws cloudformation deploy --stack-name "$PILHA" --template-file aws/tarefa_diaria.yaml \
    --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset \
    --parameter-overrides "Prefixo=$PREFIXO" "VpcId=$vpc" "Subredes=$subredes" "RepoSite=$REPO_SITE" \
    "GitNome=$GIT_NOME" "GitEmail=$GIT_EMAIL" "EmailAlerta=${EMAIL_ALERTA:-}" "ParametrosSsm=$SSM"
}

imagem() {
  local repo registro
  repo=$(saida Repositorio)
  registro="${repo%%/*}"
  aws ecr get-login-password | docker login --username AWS --password-stdin "$registro"
  docker build --platform linux/amd64 -t "$repo:latest" .
  docker push "$repo:latest"
}

grava() {  # nome arquivo: o valor vai por arquivo, nunca pela linha de comando
  aws ssm put-parameter --name "$SSM/$1" --type SecureString --overwrite --value "file://$2" >/dev/null
  echo "  $SSM/$1 gravado"
}

segredos() {
  local tmp
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' RETURN
  (
    umask 077
    set -a
    # shellcheck disable=SC1091
    . ./.env
    set +a
    printf '%s' "$SIF_USER" > "$tmp/usuario"
    printf '%s' "$SIF_PASS" > "$tmp/senha"
  )
  grava sif-usuario "$tmp/usuario"
  grava sif-senha "$tmp/senha"
  grava google-token token.json
  grava google-credenciais credentials.json
  # Envio à pasta pública do app (escopo drive.file), para dar link às decisões novas (opcional).
  if [ -s token_envio.json ]; then grava google-token-envio token_envio.json; fi
  if aws ssm get-parameter --name "$SSM/github-chave" >/dev/null 2>&1; then
    echo "  $SSM/github-chave já existe (mantida)"
  else
    # Chave só deste repositório, com escrita, para o push do acervo.
    ssh-keygen -q -t ed25519 -N "" -C "$PREFIXO" -f "$tmp/github"
    gh repo deploy-key add "$tmp/github.pub" --repo "$REPO_SITE" --allow-write --title "$PREFIXO (tarefa diária)"
    grava github-chave "$tmp/github"
  fi
}

estado() {
  local bucket
  bucket=$(saida BucketEstado)
  aws s3 sync . "s3://$bucket/estado/" --exclude "*" --include "pipeline_cache.db*" --include "indice_busca.db*" \
    --include "votos_brutos/*" --include "pareceres_brutos/*" --include "legislacao_brutos/*"
}

rodar() {
  local cluster tarefa grupo subredes arn ajustes
  # O argumento vai para aws/tarefa_diaria.sh (ex.: verificar); SEM_PUBLICAR=1 segue para a tarefa.
  ajustes=$(python3 -c 'import json, sys
c = {"name": "extrator"}
if sys.argv[1]: c["command"] = [sys.argv[1]]
if sys.argv[2] == "1": c["environment"] = [{"name": "SEM_PUBLICAR", "value": "1"}]
print(json.dumps({"containerOverrides": [c]}))' "${1:-}" "${SEM_PUBLICAR:-0}")
  cluster=$(saida Cluster)
  tarefa=$(saida Tarefa)
  grupo=$(saida GrupoSeguranca)
  subredes=$(aws ec2 describe-subnets --filters Name=default-for-az,Values=true \
    --query 'Subnets[].SubnetId' --output text | tr '\t' ',')
  arn=$(aws ecs run-task --cluster "$cluster" --task-definition "$tarefa" --launch-type FARGATE \
    --network-configuration "awsvpcConfiguration={subnets=[$subredes],securityGroups=[$grupo],assignPublicIp=ENABLED}" \
    --overrides "$ajustes" --query 'tasks[0].taskArn' --output text)
  echo "Tarefa ${arn##*/} iniciada. Log: aws logs tail /ecs/$PREFIXO --follow"
  aws ecs wait tasks-stopped --cluster "$cluster" --tasks "$arn" || true
  aws ecs describe-tasks --cluster "$cluster" --tasks "$arn" \
    --query 'tasks[0].[stopCode, stoppedReason, containers[0].exitCode]' --output text
}

case "${1:-}" in
  infra | imagem | segredos | estado) "$1" ;;
  rodar) rodar "${2:-}" ;;
  *)
    sed -n '2,13p' "$0"
    exit 2
    ;;
esac
