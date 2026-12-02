#!/usr/bin/env bash
# Gera o relatório técnico em PDF, com as URLs reais dos serviços.
#
#   PROJECT=seu-projeto bash infra/relatorio.sh
#
# Lê os endereços do Cloud Run e conta as VMs restantes, substitui no
# docs/relatorio.html e imprime o PDF. Antes do deploy, os campos que ainda
# não existem aparecem como "(não implantado)".
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-central1}"
REPO="${REPO:-sd-gastos}"
SQL_INSTANCE="${SQL_INSTANCE:-sd-gastos-db}"
SAIDA="${SAIDA:-docs/relatorio.pdf}"

navegador=""
for c in chromium chromium-browser google-chrome google-chrome-stable; do
  command -v "$c" >/dev/null && { navegador=$c; break; }
done
[ -z "$navegador" ] && { echo "!! preciso do chromium ou do chrome para gerar o PDF"; exit 1; }

url() {
  gcloud run services describe "$1" --region="$REGION" --project="$PROJECT" \
    --format="value(status.url)" 2>/dev/null || true
}
ou() { [ -n "$1" ] && printf '%s' "$1" || printf '(não implantado)'; }

URL_WEB=$(ou "$(url web)")
URL_GATEWAY=$(ou "$(url gateway)")
URL_CARDS=$(ou "$(url cards)")
URL_EXPENSES=$(ou "$(url expenses)")

VMS=$(gcloud compute instances list --project="$PROJECT" --format="value(name)" 2>/dev/null | grep -c . || true)
[ -z "$VMS" ] && VMS=0

CONEXAO="${PROJECT}:${REGION}:${SQL_INSTANCE}"
REGISTRY="${REGION}-docker.pkg.dev/${PROJECT}/${REPO}"
DATA=$(LC_TIME=pt_BR.UTF-8 date '+%d/%m/%Y' 2>/dev/null || date '+%d/%m/%Y')

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
python3 - "$TMP/relatorio.html" <<PY
import io, sys
s = io.open("docs/relatorio.html", encoding="utf-8").read()
for chave, valor in {
    "{{URL_WEB}}":      "$URL_WEB",
    "{{URL_GATEWAY}}":  "$URL_GATEWAY",
    "{{URL_CARDS}}":    "$URL_CARDS",
    "{{URL_EXPENSES}}": "$URL_EXPENSES",
    "{{CONEXAO_SQL}}":  "$CONEXAO",
    "{{REGISTRY}}":     "$REGISTRY",
    "{{VMS}}":          "$VMS",
    "{{DATA}}":         "$DATA",
}.items():
    s = s.replace(chave, valor)
io.open(sys.argv[1], "w", encoding="utf-8").write(s)
PY

"$navegador" --headless --disable-gpu --no-sandbox --no-pdf-header-footer \
  --virtual-time-budget=5000 --print-to-pdf="$SAIDA" "$TMP/relatorio.html" 2>/dev/null

paginas=$(python3 -c "
import re,sys
d=open('$SAIDA','rb').read()
print(len(re.findall(rb'/Type\s*/Page[^s]', d)))")
echo "  $SAIDA — $paginas página(s)"
[ "$paginas" -gt 5 ] && echo "  !! o enunciado limita a 5 páginas"
echo "  web $URL_WEB · gateway $URL_GATEWAY · VMs ativas: $VMS"

# Os slides levam as mesmas URLs, em quatro macros no preâmbulo. Só o .tex é
# atualizado aqui: compilar é um passo à parte, com pdflatex ou no Overleaf.
SLIDES=docs/slides/apresentacao.tex
if [ -f "$SLIDES" ]; then
  macro() {
    sed -i "s|[\\]newcommand[{][\\]$1[}][{][^}]*[}]|\\\\newcommand{\\\\$1}{$2}|" "$SLIDES"
  }
  macro urlweb      "$URL_WEB"
  macro urlgateway  "$URL_GATEWAY"
  macro urlcards    "$URL_CARDS"
  macro urlexpenses "$URL_EXPENSES"
  echo "  $SLIDES atualizado — recompile os slides"
fi
