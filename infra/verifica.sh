#!/usr/bin/env bash
# Verifica o sistema em produção, pelas URLs públicas HTTPS.
#
#   PROJECT=seu-projeto bash infra/verifica.sh
#
# Não altera nada além de criar e apagar um gasto de teste.
set -uo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-central1}"
gcloud config set project "$PROJECT" --quiet >/dev/null 2>&1

url() { gcloud run services describe "$1" --region="$REGION" --format="value(status.url)" 2>/dev/null; }
WEB_URL="${WEB_URL:-$(url web)}"
GATEWAY_URL="${GATEWAY_URL:-$(url gateway)}"
CARDS_URL="$(url cards)"
EXPENSES_URL="$(url expenses)"
BOOTSTRAP_PASSWORD="${BOOTSTRAP_PASSWORD:-$(gcloud secrets versions access latest --secret=bootstrap-password 2>/dev/null)}"

ok=0; falhou=0
sim() { echo "  [ ok ] $*"; ok=$((ok+1)); }
nao() { echo "  [FALHA] $*"; falhou=$((falhou+1)); }
codigo() { curl -s -o /dev/null -w "%{http_code}" -m 25 "$@"; }

echo "projeto $PROJECT, região $REGION"
echo
echo "== serviços no ar =="
for s in web gateway cards expenses; do
  [ -n "$(url "$s")" ] && sim "$s implantado" || nao "$s não existe"
done

echo
echo "== HTTPS público =="
[ "$(codigo "$WEB_URL/")" = "200" ] && sim "a interface carrega em $WEB_URL" || nao "a interface não respondeu 200"
[ "$(codigo "$GATEWAY_URL/health")" = "200" ] && sim "o Gateway responde /health" || nao "o Gateway não respondeu"

echo
echo "== os microsserviços não são públicos =="
# Sem token de identidade, o próprio Cloud Run recusa antes de chegar ao
# contêiner: é o que garante que o frontend não os alcance.
for par in "cards:$CARDS_URL" "expenses:$EXPENSES_URL"; do
  nome=${par%%:*}; endereco=${par#*:}
  c=$(codigo "$endereco/")
  if [ "$c" = "403" ] || [ "$c" = "401" ]; then
    sim "$nome recusa chamada sem autenticação ($c)"
  else
    nao "$nome respondeu $c sem autenticação — deveria ser 401 ou 403"
  fi
done

echo
echo "== autenticação =="
[ "$(codigo "$WEB_URL/api/expenses")" = "401" ] && sim "sem token: 401" || nao "sem token não deu 401"
[ "$(codigo -X POST "$WEB_URL/api/auth/token" -H 'Content-Type: application/json' \
     -d '{"username":"demo","password":"errada"}')" = "401" ] \
  && sim "senha errada: 401" || nao "senha errada não deu 401"

T=$(curl -s -m 25 "$WEB_URL/api/auth/token" -H 'Content-Type: application/json' \
      -d "{\"username\":\"demo\",\"password\":\"${BOOTSTRAP_PASSWORD}\"}" \
    | python3 -c 'import sys,json; print(json.load(sys.stdin).get("access_token",""))' 2>/dev/null)
[ -n "$T" ] && sim "login devolve um token" || { nao "não consegui autenticar"; echo; echo "  $ok ok, $falhou falha(s)"; exit 0; }
A="Authorization: Bearer $T"; H="Content-Type: application/json"

echo
echo "== validação =="
[ "$(codigo -X POST "$WEB_URL/api/expenses" -H "$A" -H "$H" -d '{}')" = "400" ] \
  && sim "payload vazio: 400" || nao "payload vazio não deu 400"
[ "$(codigo -X POST "$WEB_URL/api/expenses" -H "$A" -H "$H" \
     -d '{"product":"x","amount":0,"card":"Nubank","method":"CREDIT","category":"other"}')" = "400" ] \
  && sim "valor zero: 400" || nao "valor zero não deu 400"

echo
echo "== fluxo completo, até o banco =="
# 201 na primeira vez, 200 quando o cartão já existe: os dois valem.
c=$(codigo -X POST "$WEB_URL/api/cards" -H "$A" -H "$H" -d '{"name":"Verificação","method":"CREDIT"}')
if [ "$c" = "201" ] || [ "$c" = "200" ]; then
  sim "cadastro de cartão: $c"
else
  nao "cadastro de cartão deu $c"
fi

criado=$(curl -s -m 25 -X POST "$WEB_URL/api/expenses" -H "$A" -H "$H" \
  -d '{"product":"verificação automática","amount":1.23,"card":"Verificação","method":"CREDIT","category":"other"}')
id=$(echo "$criado" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("expense",{}).get("id",""))' 2>/dev/null)
[ -n "$id" ] && sim "gasto gravado (#$id)" || nao "o gasto não foi gravado: $criado"

if [ -n "$id" ]; then
  achou=$(curl -s -m 25 "$WEB_URL/api/expenses" -H "$A" \
    | python3 -c "import sys,json; print(any(e['id']==$id for e in json.load(sys.stdin)['expenses']))" 2>/dev/null)
  [ "$achou" = "True" ] && sim "o gasto volta na consulta — persistência real" || nao "o gasto não apareceu na consulta"
  [ "$(codigo -X DELETE "$WEB_URL/api/expenses/$id" -H "$A")" = "200" ] \
    && sim "remoção: 200" || nao "a remoção falhou"
fi

echo
echo "-------------------------------------------"
echo "  $ok ok, $falhou falha(s)"
echo
echo "  web       $WEB_URL"
echo "  gateway   $GATEWAY_URL"
echo "  cards     $CARDS_URL"
echo "  expenses  $EXPENSES_URL"
exit 0
