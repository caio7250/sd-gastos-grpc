#!/usr/bin/env bash
# Provisiona o sistema inteiro em serviços gerenciados do GCP.
#
#   PROJECT=seu-projeto bash infra/deploy.sh
#
# Cria, nesta ordem: Artifact Registry, Cloud SQL, os segredos, as contas de
# serviço, as quatro imagens e os quatro serviços do Cloud Run. No fim aplica
# o esquema do banco, semeia dados de demonstração e verifica tudo.
#
# Pré-requisitos, que o script não faz por você:
#   - gcloud instalado e autenticado   (gcloud auth login)
#   - uma conta de faturamento ativa
#   - docker rodando                   (para construir as imagens)
#
# É idempotente: rodar de novo reaproveita o que já existe.
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-central1}"
REPO="${REPO:-sd-gastos}"
SQL_INSTANCE="${SQL_INSTANCE:-sd-gastos-db}"
SQL_TIER="${SQL_TIER:-db-f1-micro}"
DB_NAME="${DB_NAME:-expenses}"
ANTHROPIC_API_KEY="${ANTHROPIC_API_KEY:-}"
TAG="${TAG:-$(date +%Y%m%d-%H%M%S)}"

passo() { echo; echo "=====> $*"; }
ja()    { echo "       já existe: $*" >&2; }
erro()  { echo; echo "!! $*"; exit 1; }

[ -z "$PROJECT" ] || [ "$PROJECT" = "(unset)" ] &&
  erro "Defina o projeto:  PROJECT=meu-projeto bash infra/deploy.sh"
command -v docker >/dev/null || erro "docker não encontrado (preciso dele para construir as imagens)"
docker info >/dev/null 2>&1 || erro "o docker não está rodando"

gcloud config set project "$PROJECT" --quiet >/dev/null
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT" --format="value(projectNumber)")
HOST="${REGION}-docker.pkg.dev"
IMAGEM="${HOST}/${PROJECT}/${REPO}"

echo "projeto $PROJECT (${PROJECT_NUMBER})   região $REGION   tag $TAG"

# ---------------------------------------------------------------- pré-voo
passo "faturamento e APIs"
if [ "$(gcloud billing projects describe "$PROJECT" --format='value(billingEnabled)' 2>/dev/null)" != "True" ]; then
  CONTA=$(gcloud billing accounts list --filter="open=true" --format="value(name)" --limit=1 2>/dev/null | sed 's#billingAccounts/##')
  [ -z "$CONTA" ] && erro "Sem conta de faturamento aberta. Crie uma no console e rode de novo."
  gcloud billing projects link "$PROJECT" --billing-account="$CONTA"
fi
gcloud services enable run.googleapis.com sqladmin.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com \
  cloudbuild.googleapis.com storage.googleapis.com --quiet

# ------------------------------------------------------- Artifact Registry
passo "Artifact Registry"
if gcloud artifacts repositories describe "$REPO" --location="$REGION" --quiet >/dev/null 2>&1; then
  ja "repositório $REPO"
else
  gcloud artifacts repositories create "$REPO" --repository-format=docker \
    --location="$REGION" --description="Imagens do sistema de controle de gastos" --quiet
fi
gcloud auth configure-docker "$HOST" --quiet >/dev/null

# -------------------------------------------------------------- Cloud SQL
passo "Cloud SQL"
if gcloud sql instances describe "$SQL_INSTANCE" --quiet >/dev/null 2>&1; then
  ja "instância $SQL_INSTANCE"
else
  echo "       criando (10 a 15 minutos; é o passo mais demorado)"
  gcloud sql instances create "$SQL_INSTANCE" \
    --database-version=POSTGRES_16 --tier="$SQL_TIER" --region="$REGION" \
    --storage-size=10 --storage-type=HDD --quiet
fi
CONEXAO="${PROJECT}:${REGION}:${SQL_INSTANCE}"

gcloud sql databases describe "$DB_NAME" --instance="$SQL_INSTANCE" --quiet >/dev/null 2>&1 \
  && ja "banco $DB_NAME" \
  || gcloud sql databases create "$DB_NAME" --instance="$SQL_INSTANCE" --quiet

# -------------------------------------------------------------- segredos
passo "Secret Manager"
# As senhas nascem aqui e nunca são escritas em arquivo nem passadas como
# argumento do Cloud Run: ficam no Secret Manager, e o serviço as recebe como
# variável de ambiente montada a partir do segredo.
segredo() {
  local nome=$1 valor=$2
  if gcloud secrets describe "$nome" --quiet >/dev/null 2>&1; then
    ja "segredo $nome"
  else
    printf '%s' "$valor" | gcloud secrets create "$nome" --data-file=- --quiet
  fi
}
nova_senha() { openssl rand -base64 24 | tr -d '/+=\n' | cut -c1-24; }

segredo db-cards-password    "$(nova_senha)"
segredo db-expenses-password "$(nova_senha)"
segredo db-gateway-password  "$(nova_senha)"
segredo jwt-secret           "$(openssl rand -base64 48 | tr -d '\n')"
segredo bootstrap-password   "$(nova_senha)"
[ -n "$ANTHROPIC_API_KEY" ] && segredo anthropic-api-key "$ANTHROPIC_API_KEY"

ler_segredo() { gcloud secrets versions access latest --secret="$1"; }

# --------------------------------------------- usuários do banco, um por serviço
passo "usuários do banco"
usuario_sql() {
  local nome=$1 senha=$2
  if gcloud sql users list --instance="$SQL_INSTANCE" --format="value(name)" | grep -qx "$nome"; then
    gcloud sql users set-password "$nome" --instance="$SQL_INSTANCE" --password="$senha" --quiet
  else
    gcloud sql users create "$nome" --instance="$SQL_INSTANCE" --password="$senha" --quiet
  fi
}
usuario_sql cards_app    "$(ler_segredo db-cards-password)"
usuario_sql expenses_app "$(ler_segredo db-expenses-password)"
usuario_sql gateway_app  "$(ler_segredo db-gateway-password)"

# -------------------------------------------------------- contas de serviço
passo "contas de serviço"
# Uma conta por serviço: o que cada um pode fazer fica explícito, e o Gateway
# é o único com permissão de invocar os microsserviços.
conta() {
  local nome=$1
  gcloud iam service-accounts describe "${nome}@${PROJECT}.iam.gserviceaccount.com" \
    --quiet >/dev/null 2>&1 && ja "conta $nome" \
    || gcloud iam service-accounts create "$nome" --display-name="$nome" --quiet
  echo "${nome}@${PROJECT}.iam.gserviceaccount.com"
}
SA_CARDS=$(conta sd-cards)
SA_EXPENSES=$(conta sd-expenses)
SA_GATEWAY=$(conta sd-gateway)
# O frontend serve arquivos e não acessa nada do projeto, mas ganha uma conta
# própria mesmo assim: a padrão do Compute só existe se a API do Compute
# Engine já tiver sido ligada, e num projeto novo ela não foi.
SA_WEB=$(conta sd-web)

papel() {
  gcloud projects add-iam-policy-binding "$PROJECT" \
    --member="serviceAccount:$1" --role="$2" --condition=None --quiet >/dev/null
}
for sa in "$SA_CARDS" "$SA_EXPENSES" "$SA_GATEWAY"; do
  papel "$sa" roles/cloudsql.client
done

acesso_segredo() {
  gcloud secrets add-iam-policy-binding "$1" \
    --member="serviceAccount:$2" --role=roles/secretmanager.secretAccessor --quiet >/dev/null
}
acesso_segredo db-cards-password    "$SA_CARDS"
acesso_segredo db-expenses-password "$SA_EXPENSES"
acesso_segredo db-gateway-password  "$SA_GATEWAY"
acesso_segredo jwt-secret           "$SA_GATEWAY"
acesso_segredo bootstrap-password   "$SA_GATEWAY"
[ -n "$ANTHROPIC_API_KEY" ] && acesso_segredo anthropic-api-key "$SA_GATEWAY"

# --------------------------------------------------------------- imagens
passo "construindo e publicando as imagens"
for s in cards expenses gateway; do
  echo "       $s"
  docker build -q -f "build/$s.Dockerfile" -t "${IMAGEM}/${s}:${TAG}" . >/dev/null
  docker push -q "${IMAGEM}/${s}:${TAG}" >/dev/null
done

# ------------------------------------------- microsserviços no Cloud Run
passo "microsserviços"
# --use-http2 é o que faz o Cloud Run falar h2c com o contêiner, sem o qual
# não há gRPC. --no-allow-unauthenticated mantém a URL pública mas exigindo
# um token de identidade: só quem tem roles/run.invoker entra.
servico_grpc() {
  local nome=$1 sa=$2 segredo_db=$3 usuario=$4
  gcloud run deploy "$nome" \
    --image="${IMAGEM}/${nome#sd-}:${TAG}" \
    --region="$REGION" --platform=managed \
    --service-account="$sa" \
    --use-http2 --no-allow-unauthenticated \
    --add-cloudsql-instances="$CONEXAO" \
    --set-env-vars="PGHOST=/cloudsql/${CONEXAO},PGDATABASE=${DB_NAME},PGUSER=${usuario},MANAGED_SCHEMA=true,REQUIRE_POSTGRES=true" \
    --set-secrets="PGPASSWORD=${segredo_db}:latest" \
    --min-instances=0 --max-instances=4 --memory=512Mi \
    --quiet >/dev/null
  gcloud run services describe "$nome" --region="$REGION" --format="value(status.url)"
}
URL_CARDS=$(servico_grpc cards "$SA_CARDS" db-cards-password cards_app)
echo "       cards    $URL_CARDS"
URL_EXPENSES=$(servico_grpc expenses "$SA_EXPENSES" db-expenses-password expenses_app)
echo "       expenses $URL_EXPENSES"

passo "permissões entre serviços"
# Gastos chama Cartões; o Gateway chama os dois. Ninguém mais.
gcloud run services add-iam-policy-binding cards --region="$REGION" \
  --member="serviceAccount:$SA_EXPENSES" --role=roles/run.invoker --quiet >/dev/null
gcloud run services add-iam-policy-binding cards --region="$REGION" \
  --member="serviceAccount:$SA_GATEWAY" --role=roles/run.invoker --quiet >/dev/null
gcloud run services add-iam-policy-binding expenses --region="$REGION" \
  --member="serviceAccount:$SA_GATEWAY" --role=roles/run.invoker --quiet >/dev/null

# Gastos só descobre o endereço de Cartões agora que ele existe.
gcloud run services update expenses --region="$REGION" \
  --update-env-vars="CARDS_ADDR=${URL_CARDS}" --quiet >/dev/null

# ------------------------------------------------------ Gateway e frontend
passo "API Gateway"
SEGREDOS_GW="JWT_SECRET=jwt-secret:latest,PGPASSWORD=db-gateway-password:latest,BOOTSTRAP_PASSWORD=bootstrap-password:latest"
[ -n "$ANTHROPIC_API_KEY" ] && SEGREDOS_GW="${SEGREDOS_GW},ANTHROPIC_API_KEY=anthropic-api-key:latest"

gcloud run deploy gateway \
  --image="${IMAGEM}/gateway:${TAG}" \
  --region="$REGION" --platform=managed \
  --service-account="$SA_GATEWAY" \
  --allow-unauthenticated \
  --add-cloudsql-instances="$CONEXAO" \
  --set-env-vars="CARDS_ADDR=${URL_CARDS},EXPENSES_ADDR=${URL_EXPENSES},PGHOST=/cloudsql/${CONEXAO},PGDATABASE=${DB_NAME},PGUSER=gateway_app,MANAGED_SCHEMA=true,REQUIRE_POSTGRES=true,BOOTSTRAP_USER=demo" \
  --set-secrets="$SEGREDOS_GW" \
  --min-instances=0 --max-instances=4 --memory=512Mi \
  --quiet >/dev/null
URL_GATEWAY=$(gcloud run services describe gateway --region="$REGION" --format="value(status.url)")
echo "       gateway  $URL_GATEWAY"

passo "frontend"
docker build -q -f build/web.Dockerfile -t "${IMAGEM}/web:${TAG}" . >/dev/null
docker push -q "${IMAGEM}/web:${TAG}" >/dev/null
gcloud run deploy web \
  --image="${IMAGEM}/web:${TAG}" \
  --region="$REGION" --platform=managed \
  --service-account="$SA_WEB" \
  --allow-unauthenticated \
  --set-env-vars="GATEWAY_URL=${URL_GATEWAY},GATEWAY_HOST=${URL_GATEWAY#https://}" \
  --min-instances=0 --max-instances=4 --memory=256Mi \
  --quiet >/dev/null
URL_WEB=$(gcloud run services describe web --region="$REGION" --format="value(status.url)")
echo "       web      $URL_WEB"

# ----------------------------------------------------- esquema e dados
passo "esquema do banco"
bash infra/schema.sh || erro "não consegui aplicar o esquema; veja a mensagem acima"

passo "verificação"
BOOTSTRAP_PASSWORD="$(ler_segredo bootstrap-password)" \
  GATEWAY_URL="$URL_GATEWAY" WEB_URL="$URL_WEB" bash infra/verifica.sh || true

cat > urls.txt <<FIM
web       $URL_WEB
gateway   $URL_GATEWAY
cards     $URL_CARDS     (exige token de identidade)
expenses  $URL_EXPENSES  (exige token de identidade)

usuário   demo
senha     $(ler_segredo bootstrap-password)

Cloud SQL $CONEXAO
imagens   ${IMAGEM}/{cards,expenses,gateway,web}:${TAG}
FIM
chmod 600 urls.txt

cat <<FIM

=====> pronto

  Abra:   $URL_WEB
  Login:  demo / $(ler_segredo bootstrap-password)

  As URLs e a senha também ficaram em urls.txt (fora do git).

Para apagar as VMs do trabalho anterior, se ainda existirem:

  bash infra/apaga-vms.sh

FIM
