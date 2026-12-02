#!/usr/bin/env bash
# Aplica infra/schema.sql no Cloud SQL.
#
#   PROJECT=seu-projeto bash infra/schema.sh
#
# Usa a API de importação do Cloud SQL em vez de um psql local: assim não é
# preciso ter cliente de PostgreSQL instalado nem liberar o seu IP na
# instância. O arquivo passa por um bucket temporário, que é apagado no fim.
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-central1}"
SQL_INSTANCE="${SQL_INSTANCE:-sd-gastos-db}"
DB_NAME="${DB_NAME:-expenses}"
BUCKET="gs://${PROJECT}-sd-schema"

gcloud config set project "$PROJECT" --quiet >/dev/null

gcloud storage buckets describe "$BUCKET" --quiet >/dev/null 2>&1 \
  || gcloud storage buckets create "$BUCKET" --location="$REGION" --quiet
gcloud storage cp infra/schema.sql "$BUCKET/schema.sql" --quiet

# A importação roda com a conta de serviço da instância, que precisa ler o
# objeto. A permissão é concedida só enquanto dura a importação.
SA_SQL=$(gcloud sql instances describe "$SQL_INSTANCE" --format="value(serviceAccountEmailAddress)")
gcloud storage buckets add-iam-policy-binding "$BUCKET" \
  --member="serviceAccount:${SA_SQL}" --role=roles/storage.objectViewer --quiet >/dev/null

echo "       aplicando o esquema"
# A permissão recém-concedida leva alguns segundos para valer em todo lugar, e
# a importação falha com 403 enquanto isso. Tentar de novo sai mais barato que
# mandar alguém rodar o script outra vez.
for tentativa in 1 2 3 4 5; do
  if gcloud sql import sql "$SQL_INSTANCE" "$BUCKET/schema.sql" \
       --database="$DB_NAME" --quiet; then
    break
  fi
  [ "$tentativa" = "5" ] && {
    echo "!! a importação do esquema falhou cinco vezes" >&2
    gcloud storage rm --recursive "$BUCKET" --quiet >/dev/null 2>&1 || true
    exit 1
  }
  echo "       tentativa $tentativa falhou; esperando 15s"
  sleep 15
done

gcloud storage rm --recursive "$BUCKET" --quiet >/dev/null 2>&1 || true
echo "       esquema aplicado e bucket temporário removido"
